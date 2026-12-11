"""Experimental UTC view for the 2026 IC Markets EURUSD MT5 history.

This module does not alter production data or declare the observed server-clock
interpretation to be proven. It keeps the original epochs and source timestamps,
adding a provisional UTC estimate based on IC Markets' documented 2026 GMT
offset schedule. It is deliberately restricted to this broker, symbol and year.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import shutil
import statistics
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Iterable, Literal


UTC = timezone.utc
NORMALIZATION_VERSION = "icmarkets_eurusd_server_clock_2026_v1"
SUPPORTED_SERVER = "ICMarketsSC-Demo"
SUPPORTED_SYMBOL = "EURUSD"
SUPPORTED_YEAR = 2026
DST_START_2026 = date(2026, 3, 8)
DST_END_2026 = date(2026, 11, 1)
TRANSITION_DATES_2026 = frozenset({DST_START_2026, DST_END_2026})
IC_MARKETS_HOURS_URL = "https://www.icmarkets.sc/en/trading-pricing/trading-hours"
IC_MARKETS_2026_GMT3_URL = "https://www.icmarkets.com.au/blog/us-daylight-savings-server-time-changing-to-gmt3-2026/"
IC_MARKETS_2026_GMT2_URL = "https://www.icmarkets.com.au/blog/us-daylight-savings-server-time-changing-to-gmt2-2026/"
METAQUOTES_TICKS_URL = "https://www.mql5.com/en/docs/python_metatrader5/mt5copyticksrange_py"
METAQUOTES_RATES_URL = "https://www.mql5.com/en/docs/python_metatrader5/mt5copyratesrange_py"
EURUSD_SUPPORT_CASE = "IC Markets SC 06494053 (2026-11-19)"

SourceKind = Literal["rates", "ticks"]


class TimeNormalizationError(ValueError):
    """Raised when raw epochs and the source export cannot be reconciled."""


@dataclass(frozen=True)
class TimestampEstimate:
    raw_time_utc: str
    estimated_utc: str | None
    server_utc_offset_hours: int | None
    status: str
    reason: str | None = None


def _format_utc(value: datetime, *, milliseconds: bool = False) -> str:
    spec = "milliseconds" if milliseconds else "seconds"
    return value.astimezone(UTC).isoformat(timespec=spec).replace("+00:00", "Z")


def _integer_epoch(value: object, name: str) -> int:
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, AttributeError) as exc:
        raise TimeNormalizationError(f"Invalid {name}: {value!r}") from exc
    if not number.is_finite() or number != number.to_integral_value():
        raise TimeNormalizationError(f"{name} must be a finite integer epoch.")
    return int(number)


def _epoch_datetime(epoch: int, unit: Literal["s", "ms"]) -> datetime:
    if unit == "s":
        return datetime(1970, 1, 1, tzinfo=UTC) + timedelta(seconds=epoch)
    return datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=epoch)


def _server_offset_for_wall_date(server_wall_date: date) -> tuple[int | None, str, str | None]:
    """Return the documented 2026 offset, marking both transition dates unknown."""
    if server_wall_date.year != SUPPORTED_YEAR:
        return None, "unsupported_date", "Only IC Markets EURUSD data from 2026 are covered."
    if server_wall_date in TRANSITION_DATES_2026:
        return (
            None,
            "ambiguous_transition_date",
            "The source wall-clock date is a 2026 server-offset transition date; its intraday transition time is not independently verified.",
        )
    if DST_START_2026 < server_wall_date < DST_END_2026:
        return 3, "provisional_offset_applied", None
    return 2, "provisional_offset_applied", None


def estimate_utc_from_mt5_epoch(
    epoch: object,
    *,
    unit: Literal["s", "ms"],
    server: str,
    symbol: str,
) -> TimestampEstimate:
    """Interpret an MT5 epoch as a possible IC server-wall label, provisionally.

    The raw epoch is first represented exactly as the source's current direct-UTC
    export does. An offset is then subtracted only for supported 2026 dates.
    Timestamps on either offset-transition date are intentionally left unmapped.
    """
    _assert_supported_scope(server, symbol)
    if unit not in {"s", "ms"}:
        raise TimeNormalizationError(f"Unsupported epoch unit: {unit!r}")
    integer = _integer_epoch(epoch, "epoch")
    raw_dt = _epoch_datetime(integer, unit)
    offset, status, reason = _server_offset_for_wall_date(raw_dt.date())
    raw_text = _format_utc(raw_dt, milliseconds=(unit == "ms"))
    if offset is None:
        return TimestampEstimate(raw_text, None, None, status, reason)
    estimated = raw_dt - timedelta(hours=offset)
    return TimestampEstimate(
        raw_text,
        _format_utc(estimated, milliseconds=(unit == "ms")),
        offset,
        status,
    )


def _parse_source_time(value: str) -> datetime:
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise TimeNormalizationError(f"Invalid source time_utc: {value!r}") from exc
    if parsed.tzinfo is None:
        raise TimeNormalizationError("Source time_utc must carry an explicit timezone.")
    return parsed.astimezone(UTC)


def _assert_supported_scope(server: str, symbol: str) -> None:
    if server != SUPPORTED_SERVER or symbol != SUPPORTED_SYMBOL:
        raise TimeNormalizationError(
            f"Experimental offsets are restricted to {SUPPORTED_SERVER}/{SUPPORTED_SYMBOL}."
        )


def estimate_row_timestamp(
    row: dict[str, str],
    kind: SourceKind,
    *,
    server: str,
    symbol: str,
) -> TimestampEstimate:
    """Estimate a single rates/ticks timestamp and verify it against raw fields."""
    _assert_supported_scope(server, symbol)
    if kind == "rates":
        epoch = _integer_epoch(row.get("time_epoch_s", ""), "time_epoch_s")
        direct = _epoch_datetime(epoch, "s")
        unit: Literal["s", "ms"] = "s"
    elif kind == "ticks":
        epoch = _integer_epoch(row.get("time_msc", ""), "time_msc")
        direct = _epoch_datetime(epoch, "ms")
        unit = "ms"
        seconds_value = row.get("time_epoch_s", "").strip()
        if seconds_value:
            seconds_epoch = _integer_epoch(seconds_value, "time_epoch_s")
            if seconds_epoch != epoch // 1000:
                raise TimeNormalizationError("Tick time_epoch_s and time_msc disagree.")
    else:
        raise TimeNormalizationError(f"Unsupported source kind: {kind!r}")

    source_value = row.get("time_utc", "")
    if not source_value:
        raise TimeNormalizationError("Original time_utc is missing.")
    source_dt = _parse_source_time(source_value)
    if source_dt != direct:
        raise TimeNormalizationError(
            f"Source time_utc {source_value!r} does not match the preserved epoch."
        )
    return estimate_utc_from_mt5_epoch(epoch, unit=unit, server=server, symbol=symbol)


def replay_utc_axis(frame, *, kind: SourceKind, server: str, symbol: str, clock: str, wall_ranges=None):
    """Build the engine's UTC axis from verified, original epoch fields."""
    import numpy as np
    import pandas as pd

    if kind not in ("rates", "ticks") or clock not in ("eurusd_case_06494053", "verified_utc_epoch", "verified_wall_epoch"):
        raise TimeNormalizationError("Unknown replay source kind or epoch convention.")
    if clock == "eurusd_case_06494053":
        _assert_supported_scope(server, symbol)
    if clock != "verified_wall_epoch" and wall_ranges is not None:
        raise TimeNormalizationError("Unexpected wall-clock ranges for the stated convention.")
    if {"time_utc_raw", "time_utc_estimated", "normalization_status"}.intersection(frame.columns):
        raise TimeNormalizationError("Replay requires original epoch exports, not a previous derived view.")
    columns = {"time_epoch_s", "time_utc"} | ({"time_msc"} if kind == "ticks" else set())
    if frame.empty or not columns.issubset(frame.columns):
        raise TimeNormalizationError("Replay input is empty or missing original timestamps.")

    def integers(column):
        values = pd.to_numeric(frame[column], errors="coerce")
        if not pd.api.types.is_integer_dtype(values.dtype) or values.isna().any():
            raise TimeNormalizationError(f"{column} must contain integer epochs.")
        return values

    seconds = integers("time_epoch_s")
    if kind == "ticks":
        millis = integers("time_msc")
        if not (seconds == millis // 1000).all():
            raise TimeNormalizationError("Tick epochs in seconds and milliseconds differ.")
        raw = pd.to_datetime(millis, unit="ms", errors="coerce", utc=True)
    else:
        raw = pd.to_datetime(seconds, unit="s", errors="coerce", utc=True)
    labels = frame["time_utc"].astype("string")
    if not labels.str.contains(r"(?:Z|[+-][0-9]{2}:[0-9]{2})$", na=False).all():
        raise TimeNormalizationError("Source timestamps must include explicit offsets.")
    source = pd.to_datetime(labels, format="mixed", errors="coerce", utc=True)
    if raw.isna().any() or not (raw == source).all():
        raise TimeNormalizationError("Source timestamps disagree with the preserved epochs.")
    if clock == "eurusd_case_06494053":
        day = raw.dt.normalize()
        start, end = (pd.Timestamp(date_value, tz="UTC") for date_value in (DST_START_2026, DST_END_2026))
        if (raw.dt.year != SUPPORTED_YEAR).any() or day.isin((start, end)).any():
            raise TimeNormalizationError("Replay contains unsupported years or ambiguous server transition dates.")
        offsets = np.where((day > start) & (day < end), 3, 2)
    elif clock == "verified_wall_epoch":
        if not wall_ranges:
            raise TimeNormalizationError("Missing documented wall-clock ranges.")
        offsets = np.full(len(raw), -1, dtype=int)
        previous_end, previous_offset = None, None
        for item in wall_ranges:
            start = _parse_source_time(item["raw_from"])
            end = _parse_source_time(item["raw_until_exclusive"])
            offset = item.get("offset_hours")
            if (
                (item.get("server"), item.get("symbol")) != (server, symbol)
                or not str(item.get("source") or "").strip()
                or type(offset) is not int or offset not in (2, 3)
                or start >= end or (previous_end is not None and start < previous_end)
            ):
                raise TimeNormalizationError("Invalid, overlapping or out-of-scope wall-clock range.")
            if previous_end is not None and offset != previous_offset:
                if start - previous_end < pd.Timedelta(hours=abs(offset - previous_offset)):
                    raise TimeNormalizationError("Ambiguous or skipped wall-clock hour at offset change.")
            offsets[(raw >= start) & (raw < end)] = offset
            previous_end = end
            previous_offset = offset
        if (offsets < 0).any():
            raise TimeNormalizationError("Unmapped or ambiguous wall-clock epochs.")
    else:
        offsets = np.zeros(len(raw), dtype=int)
    normalized = raw - pd.to_timedelta(offsets, unit="h")
    if not normalized.is_monotonic_increasing or (kind == "rates" and normalized.duplicated().any()):
        raise TimeNormalizationError("UTC replay axis is disordered or contains duplicate M15 times.")
    return frame.assign(time_utc_raw=frame["time_utc"], time_utc=normalized, server_utc_offset_hours=offsets)


def _headers(paths: Iterable[Path]) -> list[str]:
    union: list[str] = []
    for path in paths:
        with path.open("r", newline="", encoding="utf-8-sig") as handle:
            reader = csv.reader(handle)
            try:
                header = next(reader)
            except StopIteration as exc:
                raise TimeNormalizationError(f"Empty CSV: {path}") from exc
        if not header or "time_utc" not in header:
            raise TimeNormalizationError(f"CSV has no time_utc column: {path}")
        if "time_utc_estimated" in header or "time_utc_raw" in header:
            raise TimeNormalizationError(f"Refusing to normalize an already-derived CSV: {path}")
        for column in header:
            if column not in union:
                union.append(column)
    for column in ("time_utc_raw", "time_utc_estimated", "server_utc_offset_hours", "normalization_status"):
        if column not in union:
            union.append(column)
    return union


def normalize_csv_sources(
    sources: list[str | Path],
    destination: str | Path,
    *,
    kind: SourceKind,
    server: str,
    symbol: str,
) -> dict:
    """Stream source CSVs to a new derived CSV without changing source files."""
    _assert_supported_scope(server, symbol)
    paths = [Path(path) for path in sources]
    if not paths:
        raise TimeNormalizationError("At least one source CSV is required.")
    for path in paths:
        if not path.is_file():
            raise TimeNormalizationError(f"Source CSV does not exist: {path}")
    target = Path(destination)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        raise FileExistsError(f"Refusing to overwrite derived output: {target}")
    temporary = target.with_name(target.name + ".partial")
    if temporary.exists():
        raise FileExistsError(f"Refusing to overwrite partial output: {temporary}")

    fieldnames = _headers(paths)
    counts: Counter[str] = Counter()
    offset_counts: Counter[str] = Counter()
    first_estimated: str | None = None
    last_estimated: str | None = None
    previous_dt: datetime | None = None
    duplicate_estimated_times = 0
    out_of_order_estimated_steps = 0
    source_bytes = 0
    source_hashes: dict[str, str] = {}

    try:
        with temporary.open("w", newline="", encoding="utf-8") as output:
            writer = csv.DictWriter(output, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()
            for source in paths:
                source_bytes += source.stat().st_size
                with source.open("r", newline="", encoding="utf-8-sig") as raw_handle:
                    reader = csv.DictReader(raw_handle)
                    for row in reader:
                        counts["records"] += 1
                        estimate = estimate_row_timestamp(row, kind, server=server, symbol=symbol)
                        row["time_utc_raw"] = row.get("time_utc", "")
                        row["time_utc_estimated"] = estimate.estimated_utc or ""
                        row["server_utc_offset_hours"] = (
                            str(estimate.server_utc_offset_hours)
                            if estimate.server_utc_offset_hours is not None
                            else ""
                        )
                        row["normalization_status"] = estimate.status
                        counts[estimate.status] += 1
                        if estimate.server_utc_offset_hours is not None:
                            offset_counts[str(estimate.server_utc_offset_hours)] += 1
                        if estimate.estimated_utc is not None:
                            current = _parse_source_time(estimate.estimated_utc)
                            if first_estimated is None:
                                first_estimated = estimate.estimated_utc
                            if previous_dt is not None:
                                if current < previous_dt:
                                    out_of_order_estimated_steps += 1
                                elif current == previous_dt:
                                    duplicate_estimated_times += 1
                            previous_dt = current
                            last_estimated = estimate.estimated_utc
                        writer.writerow(row)
                source_hashes[str(source)] = _source_sha256(source)
        # The source and destination stay separate. Copying into a newly-created
        # exclusive target also works on Windows volumes where rename is denied.
        with temporary.open("rb") as source_handle, target.open("xb") as target_handle:
            shutil.copyfileobj(source_handle, target_handle, length=1024 * 1024)
            target_handle.flush()
        temporary.unlink()
    except Exception:
        # Keep the partial file as evidence; never replace any source or prior view.
        raise

    return {
        "kind": kind,
        "output": str(target),
        "source_paths": [str(path) for path in paths],
        "source_sha256": source_hashes,
        "source_bytes": source_bytes,
        "record_count": counts["records"],
        "normalization_status_counts": dict(counts),
        "offset_record_counts": dict(offset_counts),
        "first_utc_estimated": first_estimated,
        "last_utc_estimated": last_estimated,
        "duplicate_estimated_timestamp_count": duplicate_estimated_times,
        "out_of_order_estimated_steps": out_of_order_estimated_steps,
    }


def _iso_datetime(value: str) -> datetime:
    return _parse_source_time(value)


def validate_rate_tick_pair(
    rates_path: str | Path,
    ticks_path: str | Path,
    *,
    tolerance: Decimal = Decimal("0.000005000001"),
) -> dict:
    """Compare derived tick Bid OHLC with derived M15 bars, streaming ticks."""
    rates: dict[datetime, tuple[Decimal, Decimal, Decimal, Decimal]] = {}
    rate_order_errors = 0
    rate_unmapped = 0
    previous_rate: datetime | None = None
    with Path(rates_path).open("r", newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        required = {"time_utc_estimated", "normalization_status", "Open", "High", "Low", "Close"}
        if not required.issubset(reader.fieldnames or []):
            raise TimeNormalizationError("Derived rates CSV is missing validation columns.")
        for row in reader:
            if row["normalization_status"] != "provisional_offset_applied" or not row["time_utc_estimated"]:
                rate_unmapped += 1
                continue
            at = _iso_datetime(row["time_utc_estimated"])
            if previous_rate is not None and at <= previous_rate:
                rate_order_errors += 1
            previous_rate = at
            if at.second != 0 or at.microsecond != 0 or at.minute % 15:
                rate_order_errors += 1
            try:
                values = tuple(Decimal(row[column]) for column in ("Open", "High", "Low", "Close"))
            except (InvalidOperation, KeyError) as exc:
                raise TimeNormalizationError("M15 bar has invalid OHLC values.") from exc
            if at in rates:
                rate_order_errors += 1
            rates[at] = values  # type: ignore[assignment]

    compared = 0
    mismatches: list[dict] = []
    missing_ticks = 0
    unmatched_tick_bars = 0
    invalid_quotes = 0
    tick_order_errors = 0
    tick_duplicate_times = 0
    first_tick: datetime | None = None
    last_tick: datetime | None = None
    previous_tick: datetime | None = None
    current_bar: datetime | None = None
    current_ohlc: list[Decimal] | None = None
    matched_rates: set[datetime] = set()

    def finish_bar(bar_time: datetime | None, ohlc: list[Decimal] | None) -> None:
        nonlocal compared, unmatched_tick_bars
        if bar_time is None or ohlc is None:
            return
        reference = rates.get(bar_time)
        if reference is None:
            unmatched_tick_bars += 1
            return
        matched_rates.add(bar_time)
        compared += 1
        labels = ("Open", "High", "Low", "Close")
        differences = [abs(actual - expected) for actual, expected in zip(ohlc, reference)]
        if any(diff > tolerance for diff in differences):
            if len(mismatches) < 30:
                mismatches.append({
                    "time_utc_estimated": _format_utc(bar_time),
                    "fields": {
                        label: {
                            "ticks_bid": str(actual),
                            "m15": str(expected),
                            "absolute_difference": str(diff),
                        }
                        for label, actual, expected, diff in zip(labels, ohlc, reference, differences)
                        if diff > tolerance
                    },
                })

    with Path(ticks_path).open("r", newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        required = {"time_utc_estimated", "normalization_status", "bid", "ask"}
        if not required.issubset(reader.fieldnames or []):
            raise TimeNormalizationError("Derived ticks CSV is missing validation columns.")
        for row in reader:
            if row["normalization_status"] != "provisional_offset_applied" or not row["time_utc_estimated"]:
                invalid_quotes += 1
                continue
            at = _iso_datetime(row["time_utc_estimated"])
            if first_tick is None:
                first_tick = at
            last_tick = at
            if previous_tick is not None:
                if at < previous_tick:
                    tick_order_errors += 1
                elif at == previous_tick:
                    tick_duplicate_times += 1
            previous_tick = at
            try:
                bid = Decimal(row["bid"])
                ask = Decimal(row["ask"])
            except (InvalidOperation, KeyError):
                invalid_quotes += 1
                continue
            if not bid.is_finite() or not ask.is_finite() or bid <= 0 or ask <= 0 or ask < bid:
                invalid_quotes += 1
                continue
            bar_time = at.replace(minute=(at.minute // 15) * 15, second=0, microsecond=0)
            if current_bar is None:
                current_bar = bar_time
                current_ohlc = [bid, bid, bid, bid]
            elif bar_time != current_bar:
                finish_bar(current_bar, current_ohlc)
                current_bar = bar_time
                current_ohlc = [bid, bid, bid, bid]
            else:
                assert current_ohlc is not None
                current_ohlc[1] = max(current_ohlc[1], bid)
                current_ohlc[2] = min(current_ohlc[2], bid)
                current_ohlc[3] = bid
    finish_bar(current_bar, current_ohlc)
    missing_rate_bars = set(rates) - matched_rates
    outside_tick_coverage = 0
    missing_ticks = 0
    if first_tick is None or last_tick is None:
        outside_tick_coverage = len(missing_rate_bars)
    else:
        first_covered_bar = first_tick.replace(minute=(first_tick.minute // 15) * 15, second=0, microsecond=0)
        last_covered_bar = last_tick.replace(minute=(last_tick.minute // 15) * 15, second=0, microsecond=0)
        for bar_time in missing_rate_bars:
            if bar_time < first_covered_bar or bar_time > last_covered_bar:
                outside_tick_coverage += 1
            else:
                missing_ticks += 1
    return {
        "m15_bar_count": len(rates),
        "m15_unmapped_rows": rate_unmapped,
        "m15_order_or_alignment_errors": rate_order_errors,
        "ticks_compared_bars": compared,
        "ohlc_mismatch_count_reported": len(mismatches),
        "ohlc_mismatches_first_30": mismatches,
        "m15_bars_without_tick_bucket": missing_ticks,
        "m15_bars_outside_tick_coverage": outside_tick_coverage,
        "tick_buckets_without_m15_bar": unmatched_tick_bars,
        "invalid_or_unmapped_ticks": invalid_quotes,
        "tick_order_errors": tick_order_errors,
        "tick_duplicate_timestamps": tick_duplicate_times,
        "tolerance_price": str(tolerance),
        "status": "valid" if not (
            rate_unmapped or rate_order_errors or mismatches or missing_ticks
            or invalid_quotes or tick_order_errors
        ) else "needs_review",
    }


def collect_large_tick_gaps(ticks_path: str | Path, *, threshold_seconds: float = 900.0) -> list[dict]:
    """Return gaps above the threshold without interpolating prices or timestamps."""
    gaps: list[dict] = []
    previous: datetime | None = None
    with Path(ticks_path).open("r", newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            if row.get("normalization_status") != "provisional_offset_applied" or not row.get("time_utc_estimated"):
                continue
            current = _iso_datetime(row["time_utc_estimated"])
            if previous is not None:
                duration = (current - previous).total_seconds()
                if duration > threshold_seconds:
                    gaps.append({
                        "from_utc_estimated": _format_utc(previous, milliseconds=True),
                        "to_utc_estimated": _format_utc(current, milliseconds=True),
                        "duration_seconds": round(duration, 3),
                        "classification": "weekend_or_scheduled_closure_candidate"
                        if previous.weekday() == 4 and current.weekday() == 6
                        else "unresolved_gap_requires_position_indeterminacy_policy",
                    })
            previous = current
    return gaps


def summarize_session_boundaries(ticks_path: str | Path) -> dict:
    """Compare observed first/last ticks with published weekly server hours.

    This is descriptive only. IC Markets says the precise account/instrument
    session may differ from the general published schedule.
    """
    per_server_date: dict[date, dict] = {}
    with Path(ticks_path).open("r", newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        required = {"time_utc_raw", "time_utc_estimated", "server_utc_offset_hours", "normalization_status"}
        if not required.issubset(reader.fieldnames or []):
            raise TimeNormalizationError("Derived ticks CSV is missing session-validation columns.")
        for row in reader:
            if row["normalization_status"] != "provisional_offset_applied":
                continue
            raw = _parse_source_time(row["time_utc_raw"]).replace(tzinfo=None)
            estimated = _parse_source_time(row["time_utc_estimated"])
            offset = int(row["server_utc_offset_hours"])
            record = per_server_date.setdefault(raw.date(), {
                "first_server_wall": raw,
                "first_utc_estimated": estimated,
                "last_server_wall": raw,
                "last_utc_estimated": estimated,
                "offset": offset,
            })
            record["last_server_wall"] = raw
            record["last_utc_estimated"] = estimated

    friday_deltas: list[float] = []
    monday_deltas: list[float] = []
    fridays: list[dict] = []
    mondays: list[dict] = []
    for server_date, record in sorted(per_server_date.items()):
        offset = int(record["offset"])
        if server_date.weekday() == 4:
            server_close = datetime.combine(server_date, datetime.min.time()).replace(hour=23, minute=57)
            expected_utc = (server_close - timedelta(hours=offset)).replace(tzinfo=UTC)
            delta = (record["last_utc_estimated"] - expected_utc).total_seconds()
            friday_deltas.append(delta)
            fridays.append({
                "server_date": server_date.isoformat(),
                "offset_hours": offset,
                "last_tick_server_wall": record["last_server_wall"].isoformat(timespec="milliseconds"),
                "last_tick_utc_estimated": _format_utc(record["last_utc_estimated"], milliseconds=True),
                "published_close_utc": _format_utc(expected_utc),
                "seconds_from_published_close": round(delta, 3),
            })
        elif server_date.weekday() == 0:
            server_open = datetime.combine(server_date, datetime.min.time()).replace(hour=0, minute=1)
            expected_utc = (server_open - timedelta(hours=offset)).replace(tzinfo=UTC)
            delta = (record["first_utc_estimated"] - expected_utc).total_seconds()
            monday_deltas.append(delta)
            mondays.append({
                "server_date": server_date.isoformat(),
                "offset_hours": offset,
                "first_tick_server_wall": record["first_server_wall"].isoformat(timespec="milliseconds"),
                "first_tick_utc_estimated": _format_utc(record["first_utc_estimated"], milliseconds=True),
                "published_open_utc": _format_utc(expected_utc),
                "seconds_from_published_open": round(delta, 3),
            })

    def summary(values: list[float]) -> dict:
        return {
            "count": len(values),
            "median_seconds_from_schedule": round(statistics.median(values), 3) if values else None,
            "min_seconds_from_schedule": round(min(values), 3) if values else None,
            "max_seconds_from_schedule": round(max(values), 3) if values else None,
        }

    return {
        "friday_close_comparison": summary(friday_deltas),
        "monday_open_comparison": summary(monday_deltas),
        "fridays_first_20": fridays[:20],
        "mondays_first_20": mondays[:20],
        "note": "General published session reference only; IC Markets states platform symbol hours are authoritative and may vary.",
    }


def _source_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def build_eurusd_sep_nov_view(output_dir: str | Path) -> dict:
    """Build the provisional Aug-25-through-Nov-13 EURUSD derived data view."""
    repo_root = Path(__file__).resolve().parents[1]
    backtesting = repo_root / "backtesting"
    canonical = backtesting / "historical_eurusd_2026-08-25_2026-11-01"
    november_root = backtesting / "collection_runs" / "eurusd_nov2026oos_stage"
    canonical_manifest = json.loads((canonical / "market_data_manifest.json").read_text(encoding="utf-8"))
    if (
        canonical_manifest.get("account_server") != SUPPORTED_SERVER
        or canonical_manifest.get("account_type") != "DEMO"
        or canonical_manifest.get("symbol") != SUPPORTED_SYMBOL
    ):
        raise TimeNormalizationError("Canonical source manifest is outside the authorized demo/symbol scope.")
    rate_sources = [canonical / "EURUSD_M15.csv"]
    tick_sources = [canonical / "EURUSD_ticks.csv"]
    for day_dir in sorted(november_root.glob("day_*")):
        manifest_path = day_dir / "market_data_manifest.json"
        if not manifest_path.exists():
            continue
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        symbols = manifest.get("symbols", {})
        if (
            manifest.get("account_server") != SUPPORTED_SERVER
            or manifest.get("account_type") != "DEMO"
            or SUPPORTED_SYMBOL not in symbols
        ):
            raise TimeNormalizationError(f"November source manifest is outside the authorized scope: {manifest_path}")
        symbol_data = manifest.get("symbols", {}).get("EURUSD", {})
        if int(symbol_data.get("m15", {}).get("count", 0)) > 0:
            rate_sources.append(day_dir / "EURUSD_M15.csv")
        if int(symbol_data.get("ticks", {}).get("count", 0)) > 0:
            tick_sources.append(day_dir / "EURUSD_ticks.csv")

    target = Path(output_dir)
    if target.exists():
        raise FileExistsError(f"Refusing to overwrite derived view: {target}")
    target.mkdir(parents=True)
    try:
        rate_result = normalize_csv_sources(
            rate_sources, target / "EURUSD_M15.csv", kind="rates", server=SUPPORTED_SERVER, symbol=SUPPORTED_SYMBOL
        )
        tick_result = normalize_csv_sources(
            tick_sources, target / "EURUSD_ticks.csv", kind="ticks", server=SUPPORTED_SERVER, symbol=SUPPORTED_SYMBOL
        )
        pair_validation = validate_rate_tick_pair(target / "EURUSD_M15.csv", target / "EURUSD_ticks.csv")
        gaps = collect_large_tick_gaps(target / "EURUSD_ticks.csv")
        source_stats = []
        for result in (rate_result, tick_result):
            for source_text, digest in result["source_sha256"].items():
                path = Path(source_text)
                source_stats.append({
                    "path": str(path.relative_to(repo_root)),
                    "bytes": path.stat().st_size,
                    "sha256": digest,
                })
        structural_validation_passed = bool(
            pair_validation["status"] == "valid"
            and rate_result["out_of_order_estimated_steps"] == 0
            and tick_result["out_of_order_estimated_steps"] == 0
            and rate_result["normalization_status_counts"].get("ambiguous_transition_date", 0) == 0
            and tick_result["normalization_status_counts"].get("ambiguous_transition_date", 0) == 0
        )
        manifest = {
            "dataset": target.name,
            "normalization_version": NORMALIZATION_VERSION,
            "status": "provisional_experimental_view",
            "server": SUPPORTED_SERVER,
            "symbol": SUPPORTED_SYMBOL,
            "year_scope": SUPPORTED_YEAR,
            "created_at_utc": datetime.now(UTC).isoformat(),
            "interpretation": "The source epoch is treated as a server-wall-clock label encoded as a Unix epoch. This is an experimental hypothesis, not a proven MT5/IC Markets behavior.",
            "offset_rule": {
                "gmt_plus_3_dates": "2026-03-09 through 2026-10-31, excluding transition date 2026-03-08",
                "gmt_plus_2_dates": "2026 dates before 2026-03-08 and after 2026-11-01, excluding transition dates",
                "ambiguous_dates": [date_value.isoformat() for date_value in sorted(TRANSITION_DATES_2026)],
                "transition_policy": "Rows on either server-clock transition date are retained with blank estimated UTC and status ambiguous_transition_date.",
                "application": "estimated UTC = raw epoch represented as server wall-clock minus the documented date-specific offset",
            },
            "references": {
                "ic_markets_trading_hours": IC_MARKETS_HOURS_URL,
                "ic_markets_2026_gmt3_notice": IC_MARKETS_2026_GMT3_URL,
                "ic_markets_2026_gmt2_notice": IC_MARKETS_2026_GMT2_URL,
                "metaquotes_ticks_utc_contract": METAQUOTES_TICKS_URL,
                "metaquotes_rates_utc_contract": METAQUOTES_RATES_URL,
            },
            "source_transform": "Original time_utc, time_epoch_s and time_msc columns are retained; time_utc_estimated and server_utc_offset_hours are added. No source file was rewritten.",
            "rates": rate_result,
            "ticks": tick_result,
            "source_files": source_stats,
            "ohlc_bid_tick_validation": pair_validation,
            "m15_tick_coverage_note": (
                f"{pair_validation['m15_bars_outside_tick_coverage']} M15 bars precede the supplied tick coverage and are warmup only; "
                "they are not counted as OHLC mismatches or execution bars. No prices or ticks were fabricated."
            ),
            "weekly_session_boundary_comparison": summarize_session_boundaries(target / "EURUSD_ticks.csv"),
            "tick_gaps_over_15_minutes": gaps,
            "known_intraday_gap_from_source": {
                "raw_server_label_from": "2026-10-28T00:31:47.817000+00:00",
                "raw_server_label_to": "2026-10-28T00:54:53.049000+00:00",
                "estimated_utc_from": "2026-10-27T21:31:47.817Z",
                "estimated_utc_to": "2026-10-27T21:54:53.049Z",
                "duration_seconds": 1385.232,
                "handling": "Preserved as a real unresolved intraday data gap; no ticks or prices are interpolated.",
            },
            "limitations": [
                "The historical timestamp interpretation remains provisional until independently confirmed.",
                "The official MT5 UTC contract conflicts with the repeated session-boundary evidence in this account's saved history.",
                "Source request intervals were supplied as UTC; this derived output describes observed timestamp coverage but cannot independently prove the terminal's range-selection semantics.",
                "Swap, daily loss resets, and time-of-day rules must not use this view as verified until the independent time-domain check is complete.",
            ],
            "structural_validation_passed": structural_validation_passed,
            "execution_backtest_ready": False,
            "execution_backtest_blockers": [
                "Historical epoch semantics are not independently confirmed.",
                "The 2026-10-28 intraday tick gap must be handled by the existing indeterminate-position policy.",
                "Historical swap/rollover timing and UTC daily risk grouping need to be recomputed against this provisional view and verified rules.",
            ],
        }
        (target / "normalization_manifest.json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        return manifest
    except Exception:
        # Leave the newly created directory and partial artifacts for inspection.
        raise


def _main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build-eurusd-sep-nov", action="store_true")
    parser.add_argument(
        "--output-dir",
        default="backtesting/experimental_utc_view_eurusd_2026-08-25_2026-11-14",
    )
    args = parser.parse_args()
    if not args.build_eurusd_sep_nov:
        parser.error("Use --build-eurusd-sep-nov to build the explicitly scoped local view.")
    manifest = build_eurusd_sep_nov_view(args.output_dir)
    print(json.dumps({
        "output_dir": manifest["dataset"],
        "rates": {
            "records": manifest["rates"]["record_count"],
            "first_utc_estimated": manifest["rates"]["first_utc_estimated"],
            "last_utc_estimated": manifest["rates"]["last_utc_estimated"],
            "out_of_order": manifest["rates"]["out_of_order_estimated_steps"],
        },
        "ticks": {
            "records": manifest["ticks"]["record_count"],
            "first_utc_estimated": manifest["ticks"]["first_utc_estimated"],
            "last_utc_estimated": manifest["ticks"]["last_utc_estimated"],
            "out_of_order": manifest["ticks"]["out_of_order_estimated_steps"],
        },
        "ohlc_validation": manifest["ohlc_bid_tick_validation"],
        "weekly_session_boundaries": manifest["weekly_session_boundary_comparison"],
        "gap_count_over_15m": len(manifest["tick_gaps_over_15_minutes"]),
        "structural_validation_passed": manifest["structural_validation_passed"],
        "execution_backtest_ready": manifest["execution_backtest_ready"],
    }, indent=2, ensure_ascii=False))
    return 0 if manifest["structural_validation_passed"] else 2


if __name__ == "__main__":
    raise SystemExit(_main())
