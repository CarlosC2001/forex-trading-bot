"""Read-only comparison of live EURUSD ticks and MT5 historical ticks.

This module performs no account, order, position, configuration, or history-file
mutations. The real MT5 entry point is intentionally run only by the local
PowerShell wrapper after the user authorizes that one diagnostic session.
"""

from __future__ import annotations

import json
import math
import os
import socket
import struct
import sys
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Iterable


UTC = timezone.utc
NTP_EPOCH_DELTA = 2_208_988_800
NTP_HOST = "time.windows.com"
NTP_TIMEOUT_SECONDS = 2.0
SAMPLE_DEADLINE_SECONDS = 55.0
POLL_INTERVAL_SECONDS = 0.25
HISTORY_WINDOW_RADIUS_SECONDS = 8.0


def require_aware_utc_reference(reference: datetime | None) -> datetime:
    if not isinstance(reference, datetime) or reference.tzinfo is None:
        raise ValueError("UTC reference is missing or timezone-naive")
    return reference.astimezone(UTC)


def decode_ntp_response(packet: bytes) -> tuple[float, int, int]:
    """Return the server transmit epoch, stratum, and NTP mode from a response."""
    if len(packet) < 48:
        raise ValueError("short NTP response")
    first = packet[0]
    leap = first >> 6
    version = (first >> 3) & 0x07
    mode = first & 0x07
    stratum = packet[1]
    if leap == 3 or version not in (3, 4) or mode not in (4, 5):
        raise ValueError("invalid NTP response header")
    if not 1 <= stratum <= 15:
        raise ValueError("NTP server is unsynchronized or a kiss-of-death source")
    seconds, fraction = struct.unpack("!II", packet[40:48])
    if seconds == 0:
        raise ValueError("NTP transmit timestamp is missing")
    unix_seconds = seconds - NTP_EPOCH_DELTA
    return unix_seconds + fraction / 4_294_967_296.0, stratum, mode


def query_independent_utc(
    *,
    host: str = NTP_HOST,
    timeout: float = NTP_TIMEOUT_SECONDS,
    socket_module: Any = socket,
    wall_clock=time.time,
    monotonic=time.monotonic,
) -> dict[str, Any]:
    """Read one NTP reference without setting or adjusting the Windows clock."""
    before_system = float(wall_clock())
    before_mono = float(monotonic())
    request = bytearray(48)
    request[0] = 0x1B  # LI=0, VN=3, client mode.
    with socket_module.socket(socket_module.AF_INET, socket_module.SOCK_DGRAM) as sock:
        sock.settimeout(timeout)
        sock.sendto(request, (host, 123))
        packet, source = sock.recvfrom(512)
    after_mono = float(monotonic())
    after_system = float(wall_clock())
    server_tx_epoch, stratum, mode = decode_ntp_response(packet)
    round_trip = max(0.0, after_mono - before_mono)
    # The NTP transmit time precedes receipt; half-RTT is a small, explicit
    # approximation used only to place the independent reference near receipt.
    estimated_at_receipt = server_tx_epoch + round_trip / 2.0
    system_midpoint = (before_system + after_system) / 2.0
    mono_midpoint = (before_mono + after_mono) / 2.0
    return {
        "source": f"NTP:{host}",
        "source_address": str(source[0]) if source else None,
        "stratum": int(stratum),
        "mode": int(mode),
        "round_trip_seconds": round_trip,
        "uncertainty_floor_seconds": round_trip / 2.0,
        "server_transmit_utc": datetime.fromtimestamp(server_tx_epoch, UTC).isoformat(),
        "estimated_utc_at_receipt": datetime.fromtimestamp(estimated_at_receipt, UTC).isoformat(),
        "estimated_epoch_at_receipt": estimated_at_receipt,
        "mono_at_receipt": after_mono,
        "system_utc_midpoint": datetime.fromtimestamp(system_midpoint, UTC).isoformat(),
        "system_minus_independent_seconds": system_midpoint - estimated_at_receipt,
        "mono_midpoint": mono_midpoint,
    }


def validate_demo_identity(account: Any, terminal: Any, config: Any, mt5: Any) -> dict[str, bool]:
    """Compare the connected account to configured authorization without exposing it."""
    server_ok = getattr(account, "server", None) == config.EXPECTED_SERVER
    login_ok = str(getattr(account, "login", "")) == str(config.EXPECTED_ACCOUNT_LOGIN)
    demo_ok = getattr(account, "trade_mode", None) == mt5.ACCOUNT_TRADE_MODE_DEMO
    terminal_connected = bool(getattr(terminal, "connected", False))
    return {
        "terminal_connected": terminal_connected,
        "authorized_server_match": bool(server_ok),
        "authorized_identity_match": bool(login_ok and server_ok),
        "demo_account": bool(demo_ok),
        "authorized_demo_ready": bool(terminal_connected and server_ok and login_ok and demo_ok),
    }


class TickDeduplicator:
    """Accept strictly advancing millisecond timestamps; ignore repeated reads."""

    def __init__(self) -> None:
        self._last_time_msc: int | None = None

    def accept(self, tick: Any) -> bool:
        try:
            time_msc = int(tick.time_msc)
        except (AttributeError, TypeError, ValueError, OverflowError) as exc:
            raise ValueError("tick has no valid time_msc") from exc
        if time_msc <= 0:
            raise ValueError("tick time_msc must be positive")
        if self._last_time_msc is None:
            self._last_time_msc = time_msc
            return True
        if time_msc == self._last_time_msc:
            return False
        if time_msc < self._last_time_msc:
            raise ValueError("live tick timestamps moved backwards")
        self._last_time_msc = time_msc
        return True


def _value(row: Any, key: str) -> Any:
    if isinstance(row, dict):
        return row.get(key)
    try:
        return row[key]
    except (TypeError, IndexError, KeyError, ValueError):
        return getattr(row, key, None)


def _same_price(left: Any, right: Any) -> bool:
    try:
        a, b = float(left), float(right)
    except (TypeError, ValueError, OverflowError):
        return False
    return math.isfinite(a) and math.isfinite(b) and math.isclose(a, b, rel_tol=0.0, abs_tol=1e-12)


def identify_tick_matches(rows: Iterable[Any], target: dict[str, Any]) -> dict[str, Any]:
    time_exact: list[dict[str, Any]] = []
    bid_ask_exact: list[dict[str, Any]] = []
    quote_flags: list[dict[str, Any]] = []
    strict: list[dict[str, Any]] = []
    quantized: list[dict[str, Any]] = []
    tick_size = target.get("tick_size")
    for row in rows:
        row_time_msc = _value(row, "time_msc")
        try:
            delta_time_msc = int(row_time_msc) - int(target["time_msc"])
        except (TypeError, ValueError, OverflowError):
            delta_time_msc = None
        row_summary = {
            "time": _value(row, "time"),
            "time_msc": row_time_msc,
            "delta_time_msc_vs_live": delta_time_msc,
            "bid": _value(row, "bid"),
            "ask": _value(row, "ask"),
            "flags": _value(row, "flags"),
        }
        same_time = delta_time_msc == 0
        same_bid_ask = (
            _same_price(row_summary["bid"], target["bid"])
            and _same_price(row_summary["ask"], target["ask"])
        )
        same_quote_flags = same_bid_ask and row_summary["flags"] == target["flags"]
        if same_time:
            time_exact.append(row_summary)
        if same_bid_ask:
            bid_ask_exact.append(row_summary)
        if same_quote_flags:
            quote_flags.append(row_summary)
        if same_time and same_quote_flags:
            strict.append(row_summary)
        row_bid_units = _tick_units(row_summary["bid"], tick_size)
        row_ask_units = _tick_units(row_summary["ask"], tick_size)
        target_bid_units = _tick_units(target["bid"], tick_size)
        target_ask_units = _tick_units(target["ask"], tick_size)
        if (row_bid_units is not None and row_ask_units is not None
                and row_bid_units == target_bid_units and row_ask_units == target_ask_units):
            quantized.append(row_summary)
    return {
        "time_msc_exact_match_count": len(time_exact),
        "bid_ask_exact_match_count": len(bid_ask_exact),
        "quote_and_flags_match_count": len(quote_flags),
        "strict_full_match_count": len(strict),
        "exact_match_count": len(strict),
        "prices_equal_after_tick_size_quantization_count": len(quantized),
        "ambiguous_quote_fingerprint": len(quote_flags) > 1,
        "time_msc_exact_matches": time_exact,
        "bid_ask_exact_matches": bid_ask_exact,
        "quote_and_flags_matches": quote_flags,
        "strict_full_matches": strict,
        "prices_equal_after_tick_size_quantization": quantized,
    }


def _tick_units(price: Any, tick_size: Any) -> int | None:
    try:
        value = Decimal(str(price))
        step = Decimal(str(tick_size))
        if not value.is_finite() or not step.is_finite() or step <= 0:
            return None
        return int((value / step).to_integral_value(rounding=ROUND_HALF_UP))
    except (InvalidOperation, TypeError, ValueError, OverflowError):
        return None


def _numeric_json(value: Any, *, integer: bool = False) -> Any:
    if value is None:
        return None
    try:
        converted = int(value) if integer else float(value)
    except (TypeError, ValueError, OverflowError):
        return str(value)
    if isinstance(converted, float) and not math.isfinite(converted):
        return str(converted)
    return converted


def serialize_original_tick(row: Any) -> dict[str, Any]:
    """Keep every standard MqlTick field returned by COPY_TICKS_ALL."""
    integer_fields = {"time", "time_msc", "flags"}
    return {
        key: _numeric_json(_value(row, key), integer=key in integer_fields)
        for key in ("time", "time_msc", "bid", "ask", "last", "volume", "flags", "volume_real")
    }


def analyze_history_rows(
    rows: list[Any],
    *,
    target: dict[str, Any],
    start: datetime,
    end: datetime,
    tick_size: float | None,
    point: float | None,
) -> dict[str, Any]:
    serialized: list[dict[str, Any]] = []
    epochs_msc: list[int] = []
    for row in rows:
        original = serialize_original_tick(row)
        try:
            msc = int(original["time_msc"])
        except (TypeError, ValueError, OverflowError):
            msc = None
        if msc is not None:
            epochs_msc.append(msc)
        delta_raw = None if msc is None else msc - int(target["time_msc"])
        calibrated_target_msc = int(target.get("calibrated_time_msc", target["time_msc"]))
        delta_calibrated = None if msc is None else msc - calibrated_target_msc
        bid = original["bid"]
        ask = original["ask"]
        bid_delta = None if bid is None else float(bid) - float(target["bid"])
        ask_delta = None if ask is None else float(ask) - float(target["ask"])
        item = {
            "original": original,
            "comparison": {
                "delta_time_msc_vs_live_raw": delta_raw,
                "delta_seconds_vs_live_raw": None if delta_raw is None else delta_raw / 1000.0,
                "delta_time_msc_vs_live_calibrated": delta_calibrated,
                "delta_seconds_vs_live_calibrated": None if delta_calibrated is None else delta_calibrated / 1000.0,
                "bid_delta_price": bid_delta,
                "ask_delta_price": ask_delta,
                "bid_delta_points": None if bid_delta is None or not point else bid_delta / point,
                "ask_delta_points": None if ask_delta is None or not point else ask_delta / point,
                "bid_ask_equal_after_tick_size_quantization": (
                    _tick_units(bid, tick_size) == _tick_units(target["bid"], tick_size)
                    and _tick_units(ask, tick_size) == _tick_units(target["ask"], tick_size)
                    and _tick_units(bid, tick_size) is not None
                    and _tick_units(ask, tick_size) is not None
                ),
            },
        }
        serialized.append(item)

    start_epoch = start.timestamp()
    end_epoch = end.timestamp()
    in_bounds: list[bool] = []
    for item in serialized:
        timestamp = item["original"]["time_msc"]
        if timestamp is None or isinstance(timestamp, str):
            in_bounds.append(False)
        else:
            epoch = timestamp / 1000.0
            # Literal UTC epoch comparison; no server offset is applied.
            in_bounds.append(start_epoch <= epoch <= end_epoch)
    timestamps_sorted = epochs_msc == sorted(epochs_msc)
    duplicate_count = len(epochs_msc) - len(set(epochs_msc))
    match_rows = [item["original"] for item in serialized]
    matches = identify_tick_matches(match_rows, target)
    ordered_by_nearness = sorted(
        (item for item in serialized if item["comparison"]["delta_time_msc_vs_live_calibrated"] is not None),
        key=lambda item: abs(item["comparison"]["delta_time_msc_vs_live_calibrated"]),
    )[:5]
    return {
        "returned_count": len(serialized),
        "time_msc_min": min(epochs_msc) if epochs_msc else None,
        "time_msc_max": max(epochs_msc) if epochs_msc else None,
        "first_tick": serialized[0]["original"] if serialized else None,
        "last_tick": serialized[-1]["original"] if serialized else None,
        "chronological_non_decreasing": timestamps_sorted,
        "duplicate_time_msc_count": duplicate_count,
        "within_requested_window_literal_utc_count": sum(in_bounds),
        "outside_requested_window_literal_utc_count": len(in_bounds) - sum(in_bounds),
        "bounds_check": "inclusive_literal_UTC_epoch_check_only; MT5 endpoint semantics are not asserted",
        "nearest_five_to_calibrated_live_time": ordered_by_nearness,
        "matches": matches,
        "raw_ticks": serialized,
    }


def _utc_window(epoch: float, radius_seconds: float) -> tuple[datetime, datetime]:
    if not math.isfinite(float(epoch)) or radius_seconds <= 0:
        raise ValueError("invalid epoch or history window radius")
    center = datetime.fromtimestamp(float(epoch), UTC)
    return center - timedelta(seconds=radius_seconds), center + timedelta(seconds=radius_seconds)


def _query_one_window(
    mt5: Any,
    symbol: str,
    start: datetime,
    end: datetime,
    target: dict[str, Any],
    flags: int,
    *,
    tick_size: float | None,
    point: float | None,
    raw_ticks_path: Path | None,
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "start_utc": start.isoformat(),
        "end_utc": end.isoformat(),
        "start_timezone": str(start.tzinfo),
        "end_timezone": str(end.tzinfo),
    }
    record["call_started_system_utc"] = datetime.now(UTC).isoformat()
    try:
        result = mt5.copy_ticks_range(symbol, start, end, flags)
    except Exception as exc:
        record["call_finished_system_utc"] = datetime.now(UTC).isoformat()
        record.update({
            "query_ok": False,
            "exception_type": type(exc).__name__,
            "last_error": _last_error(mt5),
            "automatic_retry": False,
        })
        return record
    record["call_finished_system_utc"] = datetime.now(UTC).isoformat()
    if result is None:
        record.update({
            "query_ok": False,
            "returned_count": None,
            "last_error": _last_error(mt5),
            "automatic_retry": False,
        })
        return record
    rows = list(result)
    analysis = analyze_history_rows(
        rows,
        target=target,
        start=start,
        end=end,
        tick_size=tick_size,
        point=point,
    )
    raw_file = None
    if raw_ticks_path is not None:
        raw_ticks_path.parent.mkdir(parents=True, exist_ok=True)
        with raw_ticks_path.open("w", encoding="utf-8", newline="\n") as stream:
            for item in analysis["raw_ticks"]:
                stream.write(json.dumps(item, sort_keys=True, allow_nan=False) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        raw_file = raw_ticks_path.name
    analysis.pop("raw_ticks")
    record.update({
        "query_ok": True,
        **analysis,
        "empty_result_last_error": _last_error(mt5) if not rows else None,
        "empty_result_error_may_be_stale": not bool(rows),
        "raw_ticks_file": raw_file,
        "automatic_retry": False,
    })
    return record


def _last_error(mt5: Any) -> Any:
    try:
        return mt5.last_error()
    except Exception as exc:
        return {"error_type": type(exc).__name__}


def compare_history_windows(
    mt5: Any,
    *,
    symbol: str,
    target: dict[str, Any],
    raw_epoch: float,
    calibrated_utc_epoch: float,
    flags: int,
    tick_size: float | None = None,
    point: float | None = None,
    output_dir: Path | None = None,
    radius_seconds: float = HISTORY_WINDOW_RADIUS_SECONDS,
) -> dict[str, Any]:
    """Query small UTC-aware windows around calibrated UTC and raw MT5 epoch."""
    candidates = {
        "A_calibrated_utc": _utc_window(calibrated_utc_epoch, radius_seconds),
        "B_raw_epoch_as_utc": _utc_window(raw_epoch, radius_seconds),
    }
    cache: dict[tuple[str, str], dict[str, Any]] = {}
    results: dict[str, Any] = {}
    for label, (start, end) in candidates.items():
        key = (start.isoformat(), end.isoformat())
        if key in cache:
            results[label] = {**cache[key], "same_window_as": next(
                other for other, pair in candidates.items() if other != label and (pair[0].isoformat(), pair[1].isoformat()) == key
            )}
            continue
        label_suffix = "A" if label == "A_calibrated_utc" else "B"
        raw_path = None if output_dir is None else output_dir / f"window_{label_suffix}_raw_ticks.jsonl"
        result = _query_one_window(
            mt5,
            symbol,
            start,
            end,
            target,
            flags,
            tick_size=tick_size,
            point=point,
            raw_ticks_path=raw_path,
        )
        cache[key] = result
        results[label] = result
    return results


def replay_saved_history_windows(
    mt5: Any,
    *,
    source_report_path: Path,
    allowed_root: Path,
    output_dir: Path,
    tick_size: float | None,
    point: float | None,
) -> dict[str, Any]:
    """Repeat only the two small windows stored in a prior Tarea 50 report."""
    source_path = source_report_path.resolve()
    root_path = allowed_root.resolve()
    try:
        source_path.relative_to(root_path)
    except ValueError as exc:
        raise ValueError("replay report must be inside the approved Tarea 50 evidence root") from exc
    source = json.loads(source_path.read_text(encoding="utf-8"))
    if source.get("task") != "TAREA 50" or source.get("status") != "completed":
        raise ValueError("source report is not a completed Tarea 50 diagnostic")
    live = source.get("selected_live_tick")
    original_windows = source.get("history_windows")
    if not isinstance(live, dict) or not isinstance(original_windows, dict):
        raise ValueError("source report lacks the selected tick or original windows")
    target = {
        "time": int(live["time"]),
        "time_msc": int(live["time_msc"]),
        "bid": float(live["bid"]),
        "ask": float(live["ask"]),
        "flags": int(live["flags"]),
        "tick_size": tick_size,
        "calibrated_time_msc": int(round(require_aware_utc_reference(
            datetime.fromisoformat(live["calibrated_utc"])
        ).timestamp() * 1000.0)),
    }
    windows: dict[str, Any] = {}
    for label in ("A_calibrated_utc", "B_raw_epoch_as_utc"):
        saved = original_windows.get(label)
        if not isinstance(saved, dict) or not saved.get("start_utc") or not saved.get("end_utc"):
            raise ValueError(f"source report lacks the saved {label} bounds")
        start = require_aware_utc_reference(datetime.fromisoformat(saved["start_utc"]))
        end = require_aware_utc_reference(datetime.fromisoformat(saved["end_utc"]))
        duration = (end - start).total_seconds()
        if duration <= 0 or duration > 30:
            raise ValueError(f"saved {label} window is outside the 0-30 second safety limit")
        suffix = "A" if label == "A_calibrated_utc" else "B"
        windows[label] = _query_one_window(
            mt5,
            "EURUSD",
            start,
            end,
            target,
            mt5.COPY_TICKS_ALL,
            tick_size=tick_size,
            point=point,
            raw_ticks_path=output_dir / f"replay_window_{suffix}_raw_ticks.jsonl",
        )
        windows[label]["replayed_saved_bounds"] = True
        windows[label]["source_start_utc"] = saved["start_utc"]
        windows[label]["source_end_utc"] = saved["end_utc"]
    return {
        "mode": "replay_exact_saved_windows",
        "source_report": source_path.name,
        "selected_live_tick": {key: target[key] for key in ("time", "time_msc", "bid", "ask", "flags")},
        "comparison_tick_size": tick_size,
        "comparison_tick_size_source": "current_symbol_info_at_replay_time; not a historical specification",
        "automatic_retry": False,
        "history_windows": windows,
    }


def _tick_payload(tick: Any) -> dict[str, Any]:
    return {
        "time": int(tick.time),
        "time_msc": int(tick.time_msc),
        "bid": float(tick.bid),
        "ask": float(tick.ask),
        "flags": int(tick.flags),
    }


def _json_atomic(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True, allow_nan=False), encoding="utf-8")
    os.replace(temporary, path)


class StageLogger:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.started = time.monotonic()
        path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, stage: str, state: str, **fields: Any) -> None:
        event = {
            "system_utc": datetime.now(UTC).isoformat(),
            "elapsed_seconds": round(time.monotonic() - self.started, 4),
            "stage": stage,
            "state": state,
            **fields,
        }
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(event, sort_keys=True, allow_nan=False) + "\n")
            stream.flush()


def run_diagnostic() -> int:
    project_root = Path(os.environ["TAREA50_PROJECT_ROOT"]).resolve()
    terminal_path = Path(os.environ["TAREA50_EXISTING_TERMINAL_PATH"]).resolve()
    output_dir = Path(os.environ["TAREA50_OUTPUT_DIR"]).resolve()
    sys.path.insert(0, str(project_root))
    logger = StageLogger(output_dir / "stages.jsonl")
    report: dict[str, Any] = {
        "task": "TAREA 50",
        "scope": "read_only_live_vs_history_tick_comparison",
        "status": "running",
        "orders_or_positions_modified": False,
        "configuration_or_latches_modified": False,
        "historical_source_files_modified": False,
        "tick_symbol": "EURUSD",
        "expected_server_match_only": None,
        "authorized_identity_match_only": None,
        "demo_account": None,
    }
    mt5 = None
    initialized = False
    exit_code = 2
    try:
        logger.write("python_process", "started", python_version=sys.version.split()[0])
        import MetaTrader5 as mt5_module
        import config
        from mt5_data import calibrate_live_tick_timestamp

        mt5 = mt5_module
        report["mt5_api_version"] = getattr(mt5, "__version__", None)
        report["configuration_safety"] = {
            "signals_mode": config.TRADING_MODE == "signals",
            "real_trading_disabled": config.ALLOW_REAL_TRADING is False,
            "conservative_risk_disabled": config.ENABLE_CONSERVATIVE_RISK is False,
        }
        if not all(report["configuration_safety"].values()):
            report["status"] = "blocked"
            report["blocking_reason"] = "configured_safety_flags_not_in_required_state"
            logger.write("configuration_safety", "blocked", **report["configuration_safety"])
            return exit_code

        logger.write("existing_terminal_initialize", "started", terminal_path_verified_by_wrapper=True)
        initialized = bool(mt5.initialize(path=str(terminal_path), timeout=10_000))
        if not initialized:
            report["blocking_reason"] = "initialize_failed"
            report["mt5_error"] = _last_error(mt5)
            logger.write("existing_terminal_initialize", "failed", last_error=report["mt5_error"])
            report["status"] = "blocked"
            return exit_code
        logger.write("existing_terminal_initialize", "finished")

        logger.write("validate_authorized_demo", "started")
        terminal = mt5.terminal_info()
        account = mt5.account_info()
        if terminal is None or account is None:
            report["blocking_reason"] = "terminal_or_account_info_unavailable"
            report["mt5_error"] = _last_error(mt5)
            report["status"] = "blocked"
            logger.write("validate_authorized_demo", "failed", last_error=report["mt5_error"])
            return exit_code
        identity = validate_demo_identity(account, terminal, config, mt5)
        report.update({
            "terminal_connected": identity["terminal_connected"],
            "expected_server_match_only": identity["authorized_server_match"],
            "authorized_identity_match_only": identity["authorized_identity_match"],
            "demo_account": identity["demo_account"],
        })
        logger.write("validate_authorized_demo", "finished", **identity)
        if not identity["authorized_demo_ready"]:
            report["blocking_reason"] = "account_not_the_authorized_demo"
            report["status"] = "blocked"
            return exit_code

        if sys.version_info[:2] != (3, 10):
            report["blocking_reason"] = "python_310_required"
            report["status"] = "blocked"
            return exit_code

        replay_path_text = os.environ.get("TAREA50_REPLAY_REPORT_PATH", "").strip()
        if replay_path_text:
            logger.write("replay_saved_history_windows", "started")
            info = mt5.symbol_info("EURUSD")
            replay = replay_saved_history_windows(
                mt5,
                source_report_path=Path(replay_path_text),
                allowed_root=project_root / "backtesting" / "diagnostics" / "tarea50_runs",
                output_dir=output_dir,
                tick_size=(float(info.trade_tick_size) if info is not None else None),
                point=(float(info.point) if info is not None else None),
            )
            report["diagnostic_mode"] = replay["mode"]
            report["replay"] = replay
            report["history_tick_records_saved"] = True
            report["history_tick_records_are_raw_api_values"] = True
            report["status"] = "completed"
            logger.write("replay_saved_history_windows", "finished",
                         A_count=replay["history_windows"]["A_calibrated_utc"].get("returned_count"),
                         B_count=replay["history_windows"]["B_raw_epoch_as_utc"].get("returned_count"))
            exit_code = 0
            return exit_code

        logger.write("independent_utc_reference_before", "started", source=f"NTP:{NTP_HOST}")
        reference_before = query_independent_utc()
        logger.write("independent_utc_reference_before", "finished",
                     source=reference_before["source"],
                     estimated_utc=reference_before["estimated_utc_at_receipt"],
                     system_minus_independent_seconds=reference_before["system_minus_independent_seconds"],
                     round_trip_seconds=reference_before["round_trip_seconds"])

        info = mt5.symbol_info("EURUSD")
        if info is None:
            report["blocking_reason"] = "eurusd_symbol_info_unavailable"
            report["mt5_error"] = _last_error(mt5)
            report["status"] = "blocked"
            return exit_code
        report["eurusd_symbol_available"] = True
        report["eurusd_selected"] = bool(getattr(info, "select", False))
        report["eurusd_point"] = float(getattr(info, "point", 0.0))
        report["eurusd_tick_size"] = float(getattr(info, "trade_tick_size", 0.0))

        samples: list[dict[str, Any]] = []
        raw_ticks: list[Any] = []
        seen = TickDeduplicator()
        first_mono = float(reference_before["mono_at_receipt"])
        first_ref_epoch = float(reference_before["estimated_epoch_at_receipt"])
        deadline = time.monotonic() + SAMPLE_DEADLINE_SECONDS
        logger.write("capture_three_distinct_live_ticks", "started", maximum_wait_seconds=SAMPLE_DEADLINE_SECONDS)
        while len(samples) < 3 and time.monotonic() < deadline:
            observation_mono_before = time.monotonic()
            observation_system_before = datetime.now(UTC)
            tick = mt5.symbol_info_tick("EURUSD")
            observation_mono_after = time.monotonic()
            observation_system_after = datetime.now(UTC)
            if tick is None:
                report["blocking_reason"] = "live_tick_unavailable"
                report["mt5_error"] = _last_error(mt5)
                report["status"] = "blocked"
                logger.write("capture_three_distinct_live_ticks", "failed", last_error=report["mt5_error"])
                return exit_code
            try:
                accepted = seen.accept(tick)
            except ValueError as exc:
                report["blocking_reason"] = "invalid_or_nonmonotonic_live_tick"
                report["blocking_detail"] = str(exc)
                report["status"] = "blocked"
                logger.write("capture_three_distinct_live_ticks", "failed", detail=str(exc))
                return exit_code
            if not accepted:
                time.sleep(POLL_INTERVAL_SECONDS)
                continue
            raw = _tick_payload(tick)
            observed_mono = (observation_mono_before + observation_mono_after) / 2.0
            independent_epoch = first_ref_epoch + (observed_mono - first_mono)
            independent_utc = datetime.fromtimestamp(independent_epoch, UTC)
            system_midpoint = observation_system_before + (observation_system_after - observation_system_before) / 2
            calibration = calibrate_live_tick_timestamp(tick, independent_utc, "EURUSD", str(account.server))
            sample = {
                "sample_number": len(samples) + 1,
                "observation_utc_system_before": observation_system_before.isoformat(),
                "observation_utc_system_after": observation_system_after.isoformat(),
                "observation_utc_independent_estimate": independent_utc.isoformat(),
                "system_minus_independent_seconds": system_midpoint.timestamp() - independent_epoch,
                "raw_tick_minus_independent_seconds": raw["time_msc"] / 1000.0 - independent_epoch,
                "tick_original": raw,
            }
            if calibration is None:
                sample["calibration_valid"] = False
                samples.append(sample)
                report["samples"] = samples
                report["blocking_reason"] = "live_timestamp_calibration_rejected"
                report["status"] = "blocked"
                logger.write("capture_three_distinct_live_ticks", "failed", sample_number=len(samples))
                return exit_code
            sample["calibration_valid"] = True
            sample["calibration"] = {
                "offset_hours": int(calibration["offset_hours"]),
                "effective_utc": datetime.fromtimestamp(calibration["effective_utc_epoch"], UTC).isoformat(),
                "effective_age_seconds": float(calibration["age_seconds"]),
                "raw_time_msc_preserved": int(calibration["raw_time_msc"]),
            }
            samples.append(sample)
            raw_ticks.append(tick)
            logger.write("live_tick_sample", "finished", sample_number=len(samples),
                         time_msc=raw["time_msc"], offset_hours=sample["calibration"]["offset_hours"])
            time.sleep(POLL_INTERVAL_SECONDS)

        report["samples"] = samples
        if len(samples) != 3:
            report["blocking_reason"] = "three_distinct_live_ticks_not_observed_before_deadline"
            report["duplicate_live_reads_ignored"] = True
            report["status"] = "blocked"
            logger.write("capture_three_distinct_live_ticks", "failed", distinct_count=len(samples))
            return exit_code
        offsets = {sample["calibration"]["offset_hours"] for sample in samples}
        report["live_offsets_consistent"] = len(offsets) == 1
        if len(offsets) != 1:
            report["blocking_reason"] = "live_offset_changed_during_sampling"
            report["status"] = "blocked"
            return exit_code

        logger.write("independent_utc_reference_after", "started", source=f"NTP:{NTP_HOST}")
        reference_after = query_independent_utc()
        expected_after = first_ref_epoch + (float(reference_after["mono_at_receipt"]) - first_mono)
        ntp_reference_drift = float(reference_after["estimated_epoch_at_receipt"]) - expected_after
        report["independent_reference_after"] = {
            "source": reference_after["source"],
            "estimated_utc": reference_after["estimated_utc_at_receipt"],
            "round_trip_seconds": reference_after["round_trip_seconds"],
            "drift_from_initial_reference_seconds": ntp_reference_drift,
        }
        logger.write("independent_utc_reference_after", "finished",
                     estimated_utc=reference_after["estimated_utc_at_receipt"],
                     drift_seconds=ntp_reference_drift)
        if abs(ntp_reference_drift) > 2.0:
            report["blocking_reason"] = "independent_utc_reference_not_stable"
            report["status"] = "blocked"
            return exit_code

        target_tick = _tick_payload(raw_ticks[-1])
        target_sample = samples[-1]
        raw_epoch = target_tick["time_msc"] / 1000.0
        calibrated_epoch = float(raw_ticks[-1].time_msc) / 1000.0 - target_sample["calibration"]["offset_hours"] * 3600.0
        target_tick["tick_size"] = report["eurusd_tick_size"]
        target_tick["calibrated_time_msc"] = int(round(calibrated_epoch * 1000.0))
        logger.write("compare_small_historical_windows", "started", target_time_msc=target_tick["time_msc"])
        history = compare_history_windows(
            mt5,
            symbol="EURUSD",
            target=target_tick,
            raw_epoch=raw_epoch,
            calibrated_utc_epoch=calibrated_epoch,
            flags=mt5.COPY_TICKS_ALL,
            tick_size=report["eurusd_tick_size"],
            point=report["eurusd_point"],
            output_dir=output_dir,
        )
        report["history_windows"] = history
        report["selected_live_tick"] = {
            **target_tick,
            "observation_utc_independent_estimate": target_sample["observation_utc_independent_estimate"],
            "calibrated_utc": target_sample["calibration"]["effective_utc"],
            "offset_hours": target_sample["calibration"]["offset_hours"],
        }
        report["status"] = "completed"
        report["history_tick_records_saved"] = True
        report["history_tick_records_are_raw_api_values"] = True
        report["orders_or_positions_modified"] = False
        report["configuration_or_latches_modified"] = False
        report["historical_source_files_modified"] = False
        logger.write("compare_small_historical_windows", "finished",
                     utc_window_exact_matches=history["A_calibrated_utc"].get("matches", {}).get("exact_match_count"),
                     raw_window_exact_matches=history["B_raw_epoch_as_utc"].get("matches", {}).get("exact_match_count"))
        exit_code = 0
        return exit_code
    except Exception as exc:
        report["status"] = "failed"
        report["error_type"] = type(exc).__name__
        report["error_message"] = str(exc)[:300]
        try:
            logger.write("diagnostic", "failed", error_type=type(exc).__name__)
        except Exception:
            pass
        return 2
    finally:
        if initialized and mt5 is not None:
            try:
                logger.write("python_mt5_api_shutdown", "started")
                mt5.shutdown()
                logger.write("python_mt5_api_shutdown", "finished", terminal_process_not_terminated=True)
            except Exception as exc:
                report["mt5_shutdown_error_type"] = type(exc).__name__
        report["finished_utc_system"] = datetime.now(UTC).isoformat()
        report["elapsed_seconds"] = round(time.monotonic() - logger.started, 4)
        try:
            _json_atomic(output_dir / "report.json", report)
            print(json.dumps(report, indent=2, sort_keys=True, allow_nan=False), flush=True)
        except Exception as exc:
            print(json.dumps({"status": "failed_to_write_report", "error_type": type(exc).__name__}), flush=True)


if __name__ == "__main__":
    raise SystemExit(run_diagnostic())
