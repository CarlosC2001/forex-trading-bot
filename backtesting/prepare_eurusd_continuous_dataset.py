"""Assemble the preserved EURUSD Sep-Oct history for a later continuous replay.

This is an offline operation: it does not connect to MT5 or run the strategy.
All original source folders remain untouched.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import os
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import pandas as pd

from indicators import add_indicators


ROOT = Path(__file__).resolve().parent.parent
BACKTESTING = ROOT / "backtesting"
SEPTEMBER = BACKTESTING / "historical_eurusd_2026-08-25_2026-10-01"
OCTOBER_PROBE = BACKTESTING / "collection_runs" / "eurusd_oct2026probe_stage"
OCTOBER_BATCHES = [
    ("eurusd_oct2026b1_stage", date(2026, 10, 2), date(2026, 10, 6)),
    ("eurusd_oct2026b2_stage", date(2026, 10, 7), date(2026, 10, 11)),
    ("eurusd_oct2026b3_stage", date(2026, 10, 12), date(2026, 10, 16)),
    ("eurusd_oct2026b4_stage", date(2026, 10, 17), date(2026, 10, 21)),
    ("eurusd_oct2026b5_stage", date(2026, 10, 22), date(2026, 10, 26)),
    ("eurusd_oct2026b6_stage", date(2026, 10, 27), date(2026, 10, 31)),
]
TARGET = BACKTESTING / "historical_eurusd_2026-08-25_2026-11-01"
BASELINE = BACKTESTING / "hypothetical_eurusd_september_baseline_20261116T155652Z"
UTC = timezone.utc
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
POINT = 0.00001
OHLC_TOLERANCE = POINT / 2 + 1e-12


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def read_rows(path: Path):
    with path.open("r", newline="", encoding="utf-8-sig") as handle:
        yield from csv.DictReader(handle)


def parse_utc(value: str, label: str) -> datetime:
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None or stamp.utcoffset() != timedelta(0):
        raise RuntimeError(f"{label}: expected explicit UTC timestamp, found {value!r}.")
    return stamp.astimezone(UTC)


def epoch_ms(stamp: datetime) -> int:
    return int((stamp - EPOCH).total_seconds() * 1000)


def require_demo(manifest: dict, label: str) -> None:
    if manifest.get("account_type") != "DEMO" or manifest.get("account_server") != "ICMarketsSC-Demo":
        raise RuntimeError(f"{label}: source does not identify ICMarketsSC-Demo DEMO.")


def daily_folder(day: date) -> Path:
    if day == date(2026, 10, 1):
        return OCTOBER_PROBE / "day_2026-10-01"
    for stage, first, last in OCTOBER_BATCHES:
        if first <= day <= last:
            return BACKTESTING / "collection_runs" / stage / f"day_{day.isoformat()}"
    raise RuntimeError(f"No October source folder configured for {day.isoformat()}.")


def baseline_positions() -> dict:
    scenarios: dict[str, dict] = {}
    for scenario in (
        "slippage_0_points_per_side",
        "slippage_1_points_per_side",
        "slippage_2_points_per_side",
        "slippage_5_points_per_side",
    ):
        folder = BASELINE / scenario
        path = folder / "open_positions_at_end.csv"
        rows = list(read_rows(path))
        equity_path = folder / "equity_curve.csv"
        equity_rows = list(read_rows(equity_path))
        selected = []
        for row in rows:
            selected.append({
                key: row.get(key)
                for key in (
                    "simulated_ticket", "symbol", "direction", "entry_time_utc",
                    "volume", "initial_risk_money", "sl", "tp", "last_mark_price",
                    "max_floating_time_utc", "positive_floating_profit_seen", "status",
                )
                if key in row
            })
        scenarios[scenario] = {
            "open_positions_at_sep_end": len(rows),
            "positions": selected,
            "last_equity_curve_row": equity_rows[-1] if equity_rows else None,
            "source_files": [
                str(path.relative_to(ROOT)),
                str(equity_path.relative_to(ROOT)),
            ],
        }
    return scenarios


def assemble() -> dict:
    if TARGET.exists() or TARGET.with_name(TARGET.name + ".partial").exists():
        raise FileExistsError(f"Refusing to overwrite {TARGET} or its staging directory.")

    sept_manifest_path = SEPTEMBER / "market_data_manifest.json"
    sept_validation_path = SEPTEMBER / "market_data_validation.json"
    sept_manifest = read_json(sept_manifest_path)
    sept_validation = read_json(sept_validation_path)
    require_demo(sept_manifest, "September validated dataset")
    if not sept_validation.get("no_synthetic_bars_or_ticks"):
        raise RuntimeError("September validation does not certify that no synthetic data were added.")

    source_files = [
        sept_manifest_path,
        sept_validation_path,
        SEPTEMBER / "EURUSD_M15.csv",
        SEPTEMBER / "EURUSD_ticks.csv",
    ]
    oct_days: dict[date, dict] = {}
    for day_number in range(31):
        day = date(2026, 10, 1) + timedelta(days=day_number)
        folder = daily_folder(day)
        manifest_path = folder / "market_data_manifest.json"
        validation_path = folder / "market_data_validation.json"
        rates_path = folder / "EURUSD_M15.csv"
        ticks_path = folder / "EURUSD_ticks.csv"
        if not all(path.is_file() for path in (manifest_path, validation_path, rates_path, ticks_path)):
            raise FileNotFoundError(f"Incomplete daily evidence for {day.isoformat()}: {folder}")
        manifest = read_json(manifest_path)
        validation = read_json(validation_path)
        require_demo(manifest, day.isoformat())
        if manifest.get("range_start_utc") != f"{day.isoformat()}T00:00:00+00:00":
            raise RuntimeError(f"{day}: incorrect manifest range start.")
        next_day = day + timedelta(days=1)
        if manifest.get("range_end_utc_exclusive") != f"{next_day.isoformat()}T00:00:00+00:00":
            raise RuntimeError(f"{day}: incorrect manifest exclusive range end.")
        if validation.get("status") not in {"valid", "no_quotes_weekend"} or validation.get("errors"):
            raise RuntimeError(f"{day}: daily validation did not pass: {validation.get('errors')}")
        rate_count = sum(1 for _ in read_rows(rates_path))
        tick_count = sum(1 for _ in read_rows(ticks_path))
        if rate_count != validation["m15"]["count"] or tick_count != validation["ticks"]["count"]:
            raise RuntimeError(f"{day}: CSV counts differ from the daily validation report.")
        if rate_count != manifest["symbols"]["EURUSD"]["m15"]["count"]:
            raise RuntimeError(f"{day}: M15 count differs from the collection manifest.")
        if tick_count != manifest["symbols"]["EURUSD"]["ticks"]["count"]:
            raise RuntimeError(f"{day}: tick count differs from the collection manifest.")
        oct_days[day] = {
            "folder": folder,
            "manifest": manifest,
            "validation": validation,
            "m15_count": rate_count,
            "tick_count": tick_count,
        }
        source_files.extend([manifest_path, validation_path, rates_path, ticks_path])

    partial = TARGET.with_name(TARGET.name + ".partial")
    partial.mkdir(parents=False, exist_ok=False)

    # Keep the previous combined data and its source rows intact. New output gets
    # globally unique ordering IDs, while original fragment IDs are preserved.
    existing_rates = list(read_rows(SEPTEMBER / "EURUSD_M15.csv"))
    if not existing_rates:
        raise RuntimeError("September combined M15 file is empty.")
    rate_fields = list(existing_rates[0].keys())
    if "source_sequence_fragment" not in rate_fields:
        rate_fields.append("source_sequence_fragment")
    if "collection_segment" not in rate_fields:
        rate_fields.append("collection_segment")
    rates: list[tuple[datetime, dict[str, str], str]] = []
    for row in existing_rates:
        rates.append((parse_utc(row["time_utc"], "September M15"), row, row.get("collection_segment", "september_combined")))
    for day, item in oct_days.items():
        for row in read_rows(item["folder"] / "EURUSD_M15.csv"):
            rates.append((parse_utc(row["time_utc"], f"{day} M15"), row, f"day_{day.isoformat()}"))
    rates.sort(key=lambda item: item[0])

    rate_times: set[datetime] = set()
    rate_counts_by_day: Counter[str] = Counter()
    rate_values: dict[datetime, tuple[float, float, float, float]] = {}
    rates_path = partial / "EURUSD_M15.csv"
    with rates_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=rate_fields, extrasaction="ignore")
        writer.writeheader()
        for sequence, (stamp, row, source) in enumerate(rates):
            if stamp < datetime(2026, 8, 25, tzinfo=UTC) or stamp >= datetime(2026, 11, 1, tzinfo=UTC):
                raise RuntimeError(f"M15 timestamp outside combined range: {stamp.isoformat()}.")
            if stamp.minute % 15 or stamp.second or stamp.microsecond:
                raise RuntimeError(f"M15 timestamp is not aligned to a 15-minute UTC boundary: {stamp.isoformat()}.")
            if stamp in rate_times:
                raise RuntimeError(f"Duplicate M15 bar timestamp across sources: {stamp.isoformat()}.")
            rate_times.add(stamp)
            rate_counts_by_day[stamp.date().isoformat()] += 1
            if int(row["time_epoch_s"]) != int(stamp.timestamp()):
                raise RuntimeError(f"M15 time_epoch_s mismatch at {stamp.isoformat()}.")
            ohlc = tuple(float(row[key]) for key in ("Open", "High", "Low", "Close"))
            if not all(math.isfinite(value) and value > 0 for value in ohlc):
                raise RuntimeError(f"Invalid M15 OHLC at {stamp.isoformat()}.")
            if ohlc[1] < max(ohlc[0], ohlc[2], ohlc[3]) or ohlc[2] > min(ohlc[0], ohlc[1], ohlc[3]):
                raise RuntimeError(f"Inconsistent M15 OHLC at {stamp.isoformat()}.")
            rate_values[stamp] = ohlc
            record = dict(row)
            record["source_sequence_fragment"] = row.get("source_sequence_fragment") or row.get("source_sequence", "")
            record["source_sequence"] = sequence
            record["collection_segment"] = source
            writer.writerow(record)

    missing_weekday_dates = []
    for day_number in range((date(2026, 10, 31) - date(2026, 8, 25)).days + 1):
        day = date(2026, 8, 25) + timedelta(days=day_number)
        count = rate_counts_by_day[day.isoformat()]
        if day.weekday() < 5 and count != 96:
            missing_weekday_dates.append({"date_utc": day.isoformat(), "m15_count": count})
    if missing_weekday_dates:
        raise RuntimeError(f"Weekday M15 coverage is incomplete: {missing_weekday_dates[:12]}")

    tick_fields = [
        "time_utc", "time_epoch_s", "time_msc", "source_sequence",
        "source_sequence_fragment", "collection_segment", "bid", "ask",
        "last", "volume", "flags", "volume_real",
    ]
    tick_sources = [(SEPTEMBER / "EURUSD_ticks.csv", "september_combined")]
    tick_sources.extend(
        (item["folder"] / "EURUSD_ticks.csv", f"day_{day.isoformat()}")
        for day, item in oct_days.items()
    )
    ticks_path = partial / "EURUSD_ticks.csv"
    tick_count = duplicate_tick_timestamps = out_of_order = invalid_quotes = crossed_quotes = 0
    full_duplicate_adjacent_rows = 0
    first_tick = last_tick = previous_tick = None
    previous_signature = None
    max_gap_seconds = 0.0
    long_gaps: list[dict] = []
    spread_sum = 0.0
    spread_min = math.inf
    spread_max = -math.inf
    zero_spreads = 0
    bid_bars: dict[datetime, list[float]] = {}
    with ticks_path.open("w", newline="", encoding="utf-8") as output_handle:
        writer = csv.DictWriter(output_handle, fieldnames=tick_fields, extrasaction="ignore")
        writer.writeheader()
        for source_path, default_segment in tick_sources:
            for row in read_rows(source_path):
                stamp = parse_utc(row["time_utc"], f"{source_path.parent.name} ticks")
                if stamp < datetime(2026, 9, 1, tzinfo=UTC) or stamp >= datetime(2026, 11, 1, tzinfo=UTC):
                    raise RuntimeError(f"Tick outside combined half-open period: {stamp.isoformat()}.")
                if int(row["time_epoch_s"]) != int(stamp.timestamp()) or int(row["time_msc"]) != epoch_ms(stamp):
                    raise RuntimeError(f"Tick source epoch mismatch at {stamp.isoformat()}.")
                if previous_tick is not None:
                    if stamp < previous_tick:
                        out_of_order += 1
                        raise RuntimeError(f"Tick chronology regressed at {stamp.isoformat()}.")
                    gap_seconds = (stamp - previous_tick).total_seconds()
                    max_gap_seconds = max(max_gap_seconds, gap_seconds)
                    if stamp == previous_tick:
                        duplicate_tick_timestamps += 1
                    if gap_seconds > 900:
                        gap = {
                            "from_utc": previous_tick.isoformat(),
                            "to_utc": stamp.isoformat(),
                            "duration_seconds": gap_seconds,
                        }
                        long_gaps.append(gap)
                        if previous_tick.date() == stamp.date() and stamp.weekday() < 5:
                            gap["classification"] = "same-weekday intraday gap; not a weekend closure"
                    previous_tick = stamp
                else:
                    first_tick = stamp
                    previous_tick = stamp
                bid, ask = float(row["bid"]), float(row["ask"])
                if not math.isfinite(bid) or not math.isfinite(ask) or bid <= 0 or ask <= 0:
                    invalid_quotes += 1
                    raise RuntimeError(f"Invalid Bid/Ask at {stamp.isoformat()}.")
                if ask < bid:
                    crossed_quotes += 1
                    raise RuntimeError(f"Crossed Bid/Ask at {stamp.isoformat()}.")
                spread = ask - bid
                spread_sum += spread
                spread_min = min(spread_min, spread)
                spread_max = max(spread_max, spread)
                if spread == 0:
                    zero_spreads += 1

                bar_open = stamp.replace(minute=(stamp.minute // 15) * 15, second=0, microsecond=0)
                bar = bid_bars.get(bar_open)
                if bar is None:
                    bid_bars[bar_open] = [bid, bid, bid, bid]
                else:
                    bar[1] = max(bar[1], bid)
                    bar[2] = min(bar[2], bid)
                    bar[3] = bid

                signature = tuple(row.get(column, "") for column in (
                    "time_utc", "time_epoch_s", "time_msc", "bid", "ask", "last", "volume", "flags", "volume_real"
                ))
                if signature == previous_signature:
                    full_duplicate_adjacent_rows += 1
                previous_signature = signature
                record = dict(row)
                record["source_sequence_fragment"] = row.get("source_sequence_fragment") or row.get("source_sequence", "")
                record["source_sequence"] = tick_count
                record["collection_segment"] = row.get("collection_segment") or default_segment
                writer.writerow(record)
                last_tick = stamp
                tick_count += 1

    if not tick_count or first_tick is None or last_tick is None:
        raise RuntimeError("Combined tick series is empty.")
    complete_first = pd.Timestamp(first_tick).ceil("15min").to_pydatetime()
    complete_end = pd.Timestamp(last_tick).floor("15min").to_pydatetime()
    compared_bars = 0
    missing_tick_bars: list[str] = []
    ohlc_mismatches: list[dict] = []
    for bar_open in sorted(stamp for stamp in rate_times if complete_first <= stamp < complete_end):
        observed = bid_bars.get(bar_open)
        if observed is None:
            missing_tick_bars.append(bar_open.isoformat())
            continue
        expected = rate_values[bar_open]
        differences = [abs(actual - reference) for actual, reference in zip(observed, expected)]
        if max(differences) > OHLC_TOLERANCE:
            ohlc_mismatches.append({
                "bar_open_utc": bar_open.isoformat(),
                "max_difference_price": max(differences),
            })
        compared_bars += 1

    rates_frame = pd.read_csv(rates_path)
    rates_frame["time_utc"] = pd.to_datetime(rates_frame["time_utc"], utc=True)
    rates_frame.set_index("time_utc", inplace=True)
    features = add_indicators(rates_frame)
    indicator_columns = ["ema20", "ema50", "rsi", "macd", "macd_signal", "adx", "atr"]
    missing_indicator_columns = sorted(set(indicator_columns).difference(features.columns))
    if missing_indicator_columns:
        raise RuntimeError(f"Original indicator function omitted columns: {missing_indicator_columns}")
    valid_indicators = features[indicator_columns].notna().all(axis=1)
    sep_start = pd.Timestamp("2026-09-01T00:00:00Z")
    warmup_valid_bars = int((valid_indicators & (valid_indicators.index < sep_start)).sum())
    if warmup_valid_bars <= 0:
        raise RuntimeError("No valid original indicator warmup exists before 2026-09-01.")

    sep_boundary_bar = datetime(2026, 9, 30, 23, 45, tzinfo=UTC)
    oct_boundary_bar = datetime(2026, 10, 1, 0, 0, tzinfo=UTC)
    boundary_bars_consecutive = (
        sep_boundary_bar in rate_times
        and oct_boundary_bar in rate_times
        and oct_boundary_bar - sep_boundary_bar == timedelta(minutes=15)
    )
    if not boundary_bars_consecutive:
        raise RuntimeError("M15 bars are not consecutive across the September/October boundary.")
    sep_last_tick = datetime.fromisoformat(sept_validation["ticks_last_utc"]).astimezone(UTC)
    oct_first_tick = datetime.fromisoformat(oct_days[date(2026, 10, 1)]["validation"]["ticks"]["first_utc"]).astimezone(UTC)
    boundary_tick_gap_seconds = (oct_first_tick - sep_last_tick).total_seconds()
    if boundary_tick_gap_seconds < 0:
        raise RuntimeError("Tick timestamps overlap or reverse at the September/October boundary.")

    baseline_state = baseline_positions()
    warnings = []
    if missing_tick_bars:
        warnings.append(f"Complete M15 bars without ticks: {len(missing_tick_bars)}.")
    if ohlc_mismatches:
        warnings.append(f"M15/Bid-tick OHLC mismatches: {len(ohlc_mismatches)}.")
    intraday_gaps = [gap for gap in long_gaps if gap.get("classification")]
    if intraday_gaps:
        warnings.append(f"Unresolved same-weekday intraday tick gaps >15 minutes: {len(intraday_gaps)}.")

    validation = {
        "m15_count": len(rate_times),
        "m15_first_utc": min(rate_times).isoformat(),
        "m15_last_utc": max(rate_times).isoformat(),
        "m15_weekday_missing_dates": missing_weekday_dates,
        "ticks_count": tick_count,
        "ticks_first_utc": first_tick.isoformat(),
        "ticks_last_utc": last_tick.isoformat(),
        "out_of_order_ticks": out_of_order,
        "duplicate_tick_timestamps_preserved": duplicate_tick_timestamps,
        "complete_duplicate_adjacent_tick_rows": full_duplicate_adjacent_rows,
        "invalid_bid_ask_rows": invalid_quotes,
        "crossed_bid_ask_rows": crossed_quotes,
        "spread": {
            "count": tick_count,
            "zero_count": zero_spreads,
            "zero_percent": zero_spreads / tick_count * 100.0,
            "min_price": spread_min,
            "max_price": spread_max,
            "mean_price": spread_sum / tick_count,
            "point_price_reference": POINT,
        },
        "tick_gaps_over_15_minutes": {
            "count_including_weekend_closures": len(long_gaps),
            "max_gap_seconds": max_gap_seconds,
            "same_weekday_intraday_count": len(intraday_gaps),
            "same_weekday_intraday_intervals": intraday_gaps,
        },
        "m15_bid_tick_consistency": {
            "bars_compared": compared_bars,
            "missing_tick_bars": missing_tick_bars[:20],
            "missing_tick_bar_count": len(missing_tick_bars),
            "mismatches_first_20": ohlc_mismatches[:20],
            "mismatch_count": len(ohlc_mismatches),
            "tolerance_price": OHLC_TOLERANCE,
            "bar_source": "BID",
        },
        "september_october_boundary": {
            "last_m15_open_september_utc": sep_boundary_bar.isoformat(),
            "first_m15_open_october_utc": oct_boundary_bar.isoformat(),
            "m15_bars_consecutive": boundary_bars_consecutive,
            "last_tick_september_utc": sep_last_tick.isoformat(),
            "first_tick_october_utc": oct_first_tick.isoformat(),
            "tick_gap_seconds": boundary_tick_gap_seconds,
        },
        "indicator_warmup": {
            "valid_original_indicator_bars_before_2026_09_01": warmup_valid_bars,
            "indicators": indicator_columns,
            "strategy_signals_evaluated": False,
        },
        "no_synthetic_bars_or_ticks": True,
        "execution_data_readiness": "needs_gap_review" if intraday_gaps or missing_tick_bars or ohlc_mismatches else "ready",
        "warnings": warnings,
        "timestamp_policy": "Original UTC strings and epoch fields preserved; no GMT offset applied.",
        "validated_at_utc": datetime.now(UTC).isoformat(),
    }
    (partial / "market_data_validation.json").write_text(json.dumps(validation, indent=2, sort_keys=True), encoding="utf-8")

    input_hashes = {str(path.relative_to(ROOT)): sha256(path) for path in sorted(set(source_files))}
    manifest = {
        "dataset": TARGET.name,
        "account_server": "ICMarketsSC-Demo",
        "account_type": "DEMO",
        "symbol": "EURUSD",
        "timeframe": "M15",
        "m15_range_start_utc": "2026-08-25T00:00:00+00:00",
        "m15_range_end_utc_exclusive": "2026-11-01T00:00:00+00:00",
        "ticks_range_start_utc": "2026-09-01T00:00:00+00:00",
        "ticks_range_end_utc_exclusive": "2026-11-01T00:00:00+00:00",
        "bar_price_source": "BID",
        "execution_quotes": {
            "BUY_entry": "ASK",
            "SELL_entry": "BID",
            "BUY_exit": "BID",
            "SELL_exit": "ASK",
        },
        "source_data_hashes_sha256": input_hashes,
        "source_dataset": str(SEPTEMBER.relative_to(ROOT)),
        "october_daily_sources": {
            day.isoformat(): {
                "folder": str(item["folder"].relative_to(ROOT)),
                "m15_count": item["m15_count"],
                "ticks_count": item["tick_count"],
                "daily_status": item["validation"]["status"],
                "daily_warnings": item["validation"]["warnings"],
            }
            for day, item in oct_days.items()
        },
        "continuous_simulation": {
            "september_baseline": str(BASELINE.relative_to(ROOT)),
            "september_open_positions_by_scenario": baseline_state,
            "engine_checkpoint_resume": "not available; preserve continuity by replaying continuously from September with the same assumptions and initial equity",
            "break_even_trailing_state_saved_for_resume": False,
            "this_step_ran_simulation": False,
            "synthetic_positions_or_month_end_liquidation": False,
        },
        "prepared_at_utc": datetime.now(UTC).isoformat(),
    }
    (partial / "market_data_manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")

    # Promote only the new combined folder; preserve all input datasets.
    os.replace(partial, TARGET)
    return {
        "target": str(TARGET.relative_to(ROOT)),
        "m15_count": validation["m15_count"],
        "ticks_count": tick_count,
        "m15_first_utc": validation["m15_first_utc"],
        "m15_last_utc": validation["m15_last_utc"],
        "ticks_first_utc": validation["ticks_first_utc"],
        "ticks_last_utc": validation["ticks_last_utc"],
        "ohlc_bars_compared": compared_bars,
        "ohlc_mismatches": len(ohlc_mismatches),
        "intraday_tick_gaps_over_15m": len(intraday_gaps),
        "execution_data_readiness": validation["execution_data_readiness"],
        "warnings": warnings,
        "source_hash_count": len(input_hashes),
        "synthetic_data_added": False,
    }


if __name__ == "__main__":
    print(json.dumps(assemble(), indent=2, sort_keys=True))
