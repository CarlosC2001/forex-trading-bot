"""Explicit, read-only collector for broker M15 bars and bid/ask tick history.

This command is not run automatically by the backtester. It checks the
configured DEMO identity before any request, writes only into a new output
directory, and stores MT5 epoch times as UTC without server-offset shifts.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class StageLogger:
    """Append-only, synchronously flushed stage log for bounded collection."""

    def __init__(self, path: str | Path | None = None):
        configured = path or os.environ.get("FOREX_BOT_COLLECTION_STAGE_LOG")
        self.path = Path(configured) if configured else Path(tempfile.gettempdir()) / "forexbot_mt5_collection_stages.jsonl"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.started = time.monotonic()
        self._sequence = 0
        self._lock = threading.Lock()

    def record(
        self,
        operation: str,
        state: str,
        *,
        records_count: int | None = None,
        error_code: Any = None,
        error_type: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            self._sequence += 1
            event: dict[str, Any] = {
                "timestamp_utc": _utc_now(),
                "elapsed_seconds": round(time.monotonic() - self.started, 3),
                "sequence": self._sequence,
                "operation": operation,
                "state": state,
            }
            if records_count is not None:
                event["records_count"] = int(records_count)
            if error_code is not None:
                event["error_code"] = error_code
            if error_type is not None:
                event["error_type"] = error_type
            if details:
                event["details"] = details
            file_descriptor = os.open(self.path, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
            with os.fdopen(file_descriptor, "a", encoding="utf-8", newline="\n") as handle:
                handle.write(json.dumps(event, ensure_ascii=False, separators=(",", ":"), default=str))
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            return event


def _stage(operation: str, state: str, **kwargs) -> dict[str, Any]:
    return _STAGE_LOGGER.record(operation, state, **kwargs)


def _mt5_error_code():
    try:
        error = mt5.last_error()
    except Exception:
        return None
    if isinstance(error, (tuple, list)) and error:
        return error[0]
    return error


_STAGE_LOGGER = StageLogger()
_STAGE_LOGGER.record("python_process", "started")
_STAGE_LOGGER.record("import_metatrader5", "started")
try:
    import MetaTrader5 as mt5
except BaseException as exc:
    _STAGE_LOGGER.record("import_metatrader5", "failed", error_type=type(exc).__name__)
    raise
else:
    _STAGE_LOGGER.record("import_metatrader5", "finished")

_STAGE_LOGGER.record("import_other_dependencies", "started")
try:
    import pandas as pd

    import config
    from .market_data import rates_from_mt5, utc_datetime
except BaseException as exc:
    _STAGE_LOGGER.record("import_other_dependencies", "failed", error_type=type(exc).__name__)
    raise
else:
    _STAGE_LOGGER.record("import_other_dependencies", "finished")


def _month_chunks(start: datetime, end: datetime):
    cursor = start
    while cursor < end:
        if cursor.month == 12:
            boundary = cursor.replace(year=cursor.year + 1, month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
        else:
            boundary = cursor.replace(month=cursor.month + 1, day=1, hour=0, minute=0, second=0, microsecond=0)
        chunk_end = min(boundary, end)
        yield cursor, chunk_end
        cursor = chunk_end


def _time_chunks(start: datetime, end: datetime, hours: int):
    if not 1 <= hours <= 24:
        raise ValueError("ticks_chunk_hours must be between 1 and 24.")
    cursor = start
    while cursor < end:
        chunk_end = min(cursor + timedelta(hours=hours), end)
        yield cursor, chunk_end
        cursor = chunk_end


def _write_frame(writer, frame, timestamp_column):
    if frame.empty:
        return 0
    if timestamp_column not in frame.columns:
        frame = frame.reset_index()
    rows = []
    for row in frame.to_dict("records"):
        record = dict(row)
        record[timestamp_column] = record[timestamp_column].isoformat()
        rows.append(record)
    writer.writerows(rows)
    return len(rows)


def collect(
    start: datetime,
    end: datetime,
    output_dir: str | Path,
    *,
    symbols: tuple[str, ...] | None = None,
    ticks_start: datetime | None = None,
    ticks_end: datetime | None = None,
    ticks_chunk_hours: int = 24,
    include_ticks: bool = True,
) -> dict:
    _stage("collection", "started")
    start, end = utc_datetime(start), utc_datetime(end)
    if start >= end:
        raise ValueError("start must be earlier than end.")
    if (ticks_start is None) != (ticks_end is None):
        raise ValueError("ticks_start and ticks_end must be supplied together.")
    ticks_start = utc_datetime(ticks_start) if ticks_start is not None else start
    ticks_end = utc_datetime(ticks_end) if ticks_end is not None else end
    if ticks_start >= ticks_end:
        raise ValueError("ticks_start must be earlier than ticks_end.")
    if not isinstance(ticks_chunk_hours, int) or not 1 <= ticks_chunk_hours <= 24:
        raise ValueError("ticks_chunk_hours must be an integer between 1 and 24.")
    selected_symbols = tuple(symbols or config.PAIRS)
    if not selected_symbols or len(set(selected_symbols)) != len(selected_symbols):
        raise ValueError("symbols must be a non-empty sequence without duplicates.")
    unknown = set(selected_symbols).difference(config.PAIRS)
    if unknown:
        raise ValueError(f"Symbols are not configured for this bot: {sorted(unknown)}")
    target = Path(output_dir)
    if target.exists():
        raise FileExistsError(f"Refusing to reuse or overwrite {target}.")
    staging = target.with_name(target.name + ".partial")
    if staging.exists():
        raise FileExistsError(f"Staging directory already exists: {staging}.")
    _stage("create_staging_directory", "started")
    staging.mkdir(parents=True)
    _stage("create_staging_directory", "finished")
    initialized = False
    manifest = {
        "range_start_utc": start.isoformat(),
        "range_end_utc_exclusive": end.isoformat(),
        "m15_range_start_utc": start.isoformat(),
        "m15_range_end_utc_exclusive": end.isoformat(),
        "ticks_range_start_utc": ticks_start.isoformat(),
        "ticks_range_end_utc_exclusive": ticks_end.isoformat(),
        "ticks_chunk_hours": ticks_chunk_hours,
        "ticks_requested": bool(include_ticks),
        "timestamp_source": "MetaTrader5 Python API epoch fields converted directly to UTC",
        "timestamp_transform": "time/time_msc are preserved; UTC is derived from the MT5 epoch without a server offset",
        "account_server": None,
        "account_type": None,
        "symbols": {},
    }
    try:
        _stage("mt5_initialize", "started")
        try:
            initialize_result = mt5.initialize(timeout=15_000)
        except BaseException as exc:
            _stage("mt5_initialize", "failed", error_code=_mt5_error_code(), error_type=type(exc).__name__)
            raise
        if not initialize_result:
            error_code = _mt5_error_code()
            _stage("mt5_initialize", "failed", error_code=error_code)
            raise RuntimeError(f"MT5 initialize failed with error code {error_code}.")
        initialized = True
        _stage("mt5_initialize", "finished", details={"initialized": True})

        _stage("mt5_account_info", "started")
        try:
            account = mt5.account_info()
        except BaseException as exc:
            _stage("mt5_account_info", "failed", error_code=_mt5_error_code(), error_type=type(exc).__name__)
            raise
        if account is None:
            error_code = _mt5_error_code()
            _stage("mt5_account_info", "failed", error_code=error_code)
            raise RuntimeError(f"MT5 account_info returned no account; error code {error_code}.")
        _stage("mt5_account_info", "finished", records_count=1)

        _stage("account_identity_validation", "started")
        identity_ok = (
            int(account.login) == int(config.EXPECTED_ACCOUNT_LOGIN)
            and account.server == config.EXPECTED_SERVER
            and account.trade_mode == mt5.ACCOUNT_TRADE_MODE_DEMO
        )
        if not identity_ok:
            _stage("account_identity_validation", "failed", error_type="AccountIdentityError")
            raise RuntimeError("Active terminal is not the configured authorized DEMO account.")
        manifest["account_server"] = account.server
        manifest["account_type"] = "DEMO"
        _stage(
            "account_identity_validation",
            "finished",
            records_count=1,
            details={"server": account.server, "account_type": "DEMO"},
        )

        for symbol in selected_symbols:
            _stage("mt5_symbol_info", "started", details={"symbol": symbol})
            try:
                symbol_info = mt5.symbol_info(symbol)
            except BaseException as exc:
                _stage(
                    "mt5_symbol_info", "failed", error_code=_mt5_error_code(),
                    error_type=type(exc).__name__, details={"symbol": symbol},
                )
                raise
            symbol_info_available = symbol_info is not None
            symbol_info_error = None if symbol_info_available else _mt5_error_code()
            _stage(
                "mt5_symbol_info", "finished", records_count=int(symbol_info_available),
                error_code=symbol_info_error,
                details={"symbol": symbol, "available": symbol_info_available},
            )
            rates_path = staging / f"{symbol}_M15.csv"
            rate_fields = [
                "time_utc", "time_epoch_s", "source_sequence", "Open", "High", "Low", "Close",
                "Volume", "RealVolume", "SpreadPoints",
            ]
            rate_count = 0
            rate_first = rate_last = None
            rate_duplicate_timestamps = 0
            rate_out_of_order = 0
            empty_rate_chunks = 0
            _stage("write_m15_file", "started", details={"symbol": symbol})
            with rates_path.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=rate_fields, extrasaction="ignore")
                writer.writeheader()
                for left, right in _month_chunks(start, end):
                    request_end = right - timedelta(milliseconds=1)
                    _stage(
                        "copy_rates_range", "started",
                        details={"symbol": symbol, "start_utc": left.isoformat(), "end_utc_inclusive": request_end.isoformat()},
                    )
                    try:
                        result = mt5.copy_rates_range(symbol, mt5.TIMEFRAME_M15, left, request_end)
                    except BaseException as exc:
                        _stage("copy_rates_range", "failed", error_code=_mt5_error_code(), error_type=type(exc).__name__, details={"symbol": symbol})
                        raise
                    if result is None:
                        error_code = _mt5_error_code()
                        _stage("copy_rates_range", "failed", error_code=error_code, details={"symbol": symbol})
                        raise RuntimeError(f"{symbol}: copy_rates_range returned None; MT5 error code {error_code}.")
                    _stage("copy_rates_range", "finished", records_count=len(result), details={"symbol": symbol})
                    _stage("validate_m15_chunk", "started", records_count=len(result), details={"symbol": symbol})
                    if len(result) == 0:
                        empty_rate_chunks += 1
                        _stage("validate_m15_chunk", "finished", records_count=0, details={"symbol": symbol, "empty": True})
                        continue
                    raw = pd.DataFrame(result)
                    epochs = pd.to_numeric(raw["time"], errors="coerce")
                    if epochs.isna().any():
                        raise RuntimeError(f"{symbol}: M15 response contains invalid source timestamps.")
                    epochs = epochs.astype("int64")
                    rate_duplicate_timestamps += int(epochs.duplicated().sum())
                    rate_out_of_order += int((epochs.diff() < 0).sum())
                    raw["time_epoch_s"] = epochs
                    raw["source_sequence"] = range(len(raw))
                    frame = rates_from_mt5(raw)
                    count = _write_frame(writer, frame, "time_utc")
                    _stage("validate_m15_chunk", "finished", records_count=count, details={"symbol": symbol})
                    if count:
                        rate_count += count
                        first = frame.index.min().to_pydatetime()
                        last = frame.index.max().to_pydatetime()
                        rate_first = min(rate_first, first) if rate_first else first
                        rate_last = max(rate_last, last) if rate_last else last
            _stage("write_m15_file", "finished", records_count=rate_count, details={"symbol": symbol})

            m15_summary = {
                "count": rate_count,
                "first_utc": rate_first.isoformat() if rate_first else None,
                "last_utc": rate_last.isoformat() if rate_last else None,
                "duplicate_source_timestamps": rate_duplicate_timestamps,
                "out_of_order_source_steps": rate_out_of_order,
                "empty_chunks": empty_rate_chunks,
            }
            if not include_ticks:
                manifest["symbols"][symbol] = {
                    "m15": m15_summary,
                    "ticks": {"requested": False},
                }
                continue

            tick_path = staging / f"{symbol}_ticks.csv"
            tick_fields = [
                "time_utc", "time_epoch_s", "time_msc", "source_sequence", "bid", "ask",
                "last", "volume", "flags", "volume_real",
            ]
            tick_count = 0
            tick_first = tick_last = None
            empty_tick_chunks = 0
            tick_duplicate_timestamps = 0
            tick_out_of_order = 0
            tick_invalid_quotes = 0
            tick_crossed_quotes = 0
            spread_min = None
            spread_max = None
            spread_sum = 0.0
            spread_count = 0
            tick_sequence_offset = 0
            _stage("write_ticks_file", "started", details={"symbol": symbol})
            with tick_path.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=tick_fields, extrasaction="ignore")
                writer.writeheader()
                for left, right in _time_chunks(ticks_start, ticks_end, ticks_chunk_hours):
                    request_end = right - timedelta(milliseconds=1)
                    _stage(
                        "copy_ticks_range", "started",
                        details={
                            "symbol": symbol,
                            "start_utc": left.isoformat(),
                            "end_utc_inclusive": request_end.isoformat(),
                            "copy_mode": "COPY_TICKS_INFO",
                        },
                    )
                    try:
                        result = mt5.copy_ticks_range(
                            symbol, left, request_end, mt5.COPY_TICKS_INFO
                        )
                    except BaseException as exc:
                        _stage("copy_ticks_range", "failed", error_code=_mt5_error_code(), error_type=type(exc).__name__, details={"symbol": symbol})
                        raise
                    if result is None:
                        error_code = _mt5_error_code()
                        _stage("copy_ticks_range", "failed", error_code=error_code, details={"symbol": symbol})
                        raise RuntimeError(f"{symbol}: copy_ticks_range returned None; MT5 error code {error_code}.")
                    _stage("copy_ticks_range", "finished", records_count=len(result), details={"symbol": symbol})
                    _stage("validate_tick_chunk", "started", records_count=len(result), details={"symbol": symbol})
                    if len(result) == 0:
                        empty_tick_chunks += 1
                        _stage("validate_tick_chunk", "finished", records_count=0, details={"symbol": symbol, "empty": True})
                        continue
                    # Retain both MT5's original epoch values and the normalized
                    # UTC timestamp; do not apply the current server offset.
                    raw = pd.DataFrame(result)
                    tick_epoch_ms = pd.to_numeric(raw["time_msc"], errors="coerce")
                    if tick_epoch_ms.isna().any():
                        raise RuntimeError(f"{symbol}: tick response contains invalid millisecond timestamps.")
                    tick_epoch_ms = tick_epoch_ms.astype("int64")
                    tick_duplicate_timestamps += int(tick_epoch_ms.duplicated().sum())
                    tick_out_of_order += int((tick_epoch_ms.diff() < 0).sum())
                    raw["source_sequence"] = range(tick_sequence_offset, tick_sequence_offset + len(raw))
                    epoch_seconds = pd.to_numeric(raw.pop("time"), errors="coerce")
                    if epoch_seconds.isna().any():
                        raise RuntimeError(f"{symbol}: tick response contains invalid second timestamps.")
                    raw["time_epoch_s"] = epoch_seconds.astype("int64")
                    raw["time_utc"] = pd.to_datetime(tick_epoch_ms, unit="ms", utc=True, errors="coerce")
                    if raw["time_utc"].isna().any():
                        raise RuntimeError(f"{symbol}: tick response contains invalid source timestamps.")
                    bid = pd.to_numeric(raw["bid"], errors="coerce")
                    ask = pd.to_numeric(raw["ask"], errors="coerce")
                    valid_quote = (
                        bid.map(math.isfinite) & ask.map(math.isfinite)
                        & (bid > 0) & (ask > 0) & (ask >= bid)
                    )
                    tick_invalid_quotes += int((~valid_quote).sum())
                    tick_crossed_quotes += int(((bid > 0) & (ask > 0) & (ask < bid)).sum())
                    spreads = ask[valid_quote] - bid[valid_quote]
                    if len(spreads):
                        spread_min = float(spreads.min()) if spread_min is None else min(spread_min, float(spreads.min()))
                        spread_max = float(spreads.max()) if spread_max is None else max(spread_max, float(spreads.max()))
                        spread_sum += float(spreads.sum())
                        spread_count += int(len(spreads))
                    # Keep invalid rows in the raw sample for inspection. The
                    # standard backtest loader will reject them unless repaired
                    # under an explicitly documented policy.
                    raw.sort_values("time_utc", kind="stable", inplace=True)
                    frame = raw
                    count = _write_frame(writer, frame, "time_utc")
                    _stage("validate_tick_chunk", "finished", records_count=count, details={"symbol": symbol})
                    tick_count += count
                    tick_sequence_offset += count
                    if count:
                        first = frame["time_utc"].min().to_pydatetime()
                        last = frame["time_utc"].max().to_pydatetime()
                        tick_first = min(tick_first, first) if tick_first else first
                        tick_last = max(tick_last, last) if tick_last else last
            _stage("write_ticks_file", "finished", records_count=tick_count, details={"symbol": symbol})
            manifest["symbols"][symbol] = {
                "m15": m15_summary,
                "ticks": {
                    "count": tick_count,
                    "first_utc": tick_first.isoformat() if tick_first else None,
                    "last_utc": tick_last.isoformat() if tick_last else None,
                    "empty_chunks": empty_tick_chunks,
                    "chunk_hours": ticks_chunk_hours,
                    "duplicate_source_timestamps": tick_duplicate_timestamps,
                    "out_of_order_source_steps": tick_out_of_order,
                    "invalid_bid_ask_rows": tick_invalid_quotes,
                    "crossed_bid_ask_rows": tick_crossed_quotes,
                    "spread_min": spread_min,
                    "spread_max": spread_max,
                    "spread_mean": spread_sum / spread_count if spread_count else None,
                },
            }

        _stage("write_manifest", "started")
        manifest["stage_log_path"] = str(_STAGE_LOGGER.path)
        manifest_path = staging / "market_data_manifest.json"
        manifest_path.write_text(
            json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8"
        )
        _stage("write_manifest", "finished", records_count=1)
        _stage("promote_output_directory", "started")
        os.replace(staging, target)
        _stage("promote_output_directory", "finished")
        _stage("collection", "finished", details={"output_directory": str(target)})
        return manifest
    except BaseException as exc:
        _stage("collection", "failed", error_code=_mt5_error_code() if initialized else None, error_type=type(exc).__name__)
        raise
    finally:
        if initialized:
            _stage("mt5_shutdown", "started")
            try:
                mt5.shutdown()
            except BaseException as exc:
                _stage("mt5_shutdown", "failed", error_type=type(exc).__name__)
            else:
                _stage("mt5_shutdown", "finished")


def _main_impl() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", required=True, help="ISO-8601 timestamp with explicit UTC offset")
    parser.add_argument("--end", required=True, help="ISO-8601 exclusive end timestamp with explicit UTC offset")
    parser.add_argument("--output-dir", required=True, help="New directory; existing directories are refused")
    parser.add_argument("--symbols", nargs="+", default=None, help="Configured symbols to collect; defaults to all")
    parser.add_argument("--ticks-start", help="Optional separate ISO-8601 tick start, with timezone offset")
    parser.add_argument("--ticks-end", help="Optional separate exclusive ISO-8601 tick end, with timezone offset")
    parser.add_argument("--ticks-chunk-hours", type=int, default=24, help="Maximum tick query chunk size (1-24 hours)")
    parser.add_argument(
        "--rates-only",
        action="store_true",
        help="Collect M15 rates without making any tick-history request.",
    )
    args = parser.parse_args()
    start = datetime.fromisoformat(args.start)
    end = datetime.fromisoformat(args.end)
    if start.tzinfo is None or end.tzinfo is None:
        parser.error("--start and --end must include a timezone offset.")
    if (args.ticks_start is None) != (args.ticks_end is None):
        parser.error("--ticks-start and --ticks-end must be supplied together.")
    ticks_start = datetime.fromisoformat(args.ticks_start) if args.ticks_start else None
    ticks_end = datetime.fromisoformat(args.ticks_end) if args.ticks_end else None
    if any(value is not None and value.tzinfo is None for value in (ticks_start, ticks_end)):
        parser.error("--ticks-start and --ticks-end must include a timezone offset.")
    result = collect(
        start,
        end,
        args.output_dir,
        symbols=tuple(args.symbols) if args.symbols else None,
        ticks_start=ticks_start,
        ticks_end=ticks_end,
        ticks_chunk_hours=args.ticks_chunk_hours,
        include_ticks=not args.rates_only,
    )
    print(json.dumps(result, indent=2, sort_keys=True))


def main() -> None:
    _stage("collector_main", "started")
    try:
        _main_impl()
    except BaseException as exc:
        _stage("python_process", "failed", error_type=type(exc).__name__)
        raise
    else:
        _stage("python_process", "finished")


if __name__ == "__main__":
    main()
