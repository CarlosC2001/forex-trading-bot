"""Merge already-collected EURUSD daily fragments into a validated dataset.

This offline preparation step never connects to MT5 and never alters its inputs.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import os
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd

from indicators import add_indicators


ROOT = Path(__file__).resolve().parent.parent
STAGE = ROOT / "backtesting" / "collection_runs" / "eurusd_sep2026_stage"
SAMPLE = ROOT / "backtesting" / "historical_sample_eurusd_2026-09-01_2026-09-09"
TARGET = ROOT / "backtesting" / "historical_eurusd_2026-08-25_2026-10-01"
WARMUP_START = date(2026, 8, 25)
TICK_START = date(2026, 9, 1)
END_EXCLUSIVE = date(2026, 10, 1)
UTC = timezone.utc


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def read_manifest(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def require_demo(manifest: dict, label: str) -> None:
    if manifest.get("account_type") != "DEMO" or manifest.get("account_server") != "ICMarketsSC-Demo":
        raise RuntimeError(f"{label}: source manifest does not identify ICMarketsSC-Demo DEMO.")


def parse_utc(value: str, label: str) -> datetime:
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None or stamp.utcoffset() != timedelta(0):
        raise RuntimeError(f"{label}: expected an explicit UTC timestamp, found {value!r}.")
    return stamp.astimezone(UTC)


def read_rows(path: Path) -> list[dict[str, str]]:
    with path.open("r", newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


def main() -> None:
    if TARGET.exists() or TARGET.with_name(TARGET.name + ".partial").exists():
        raise FileExistsError(f"Refusing to overwrite {TARGET} or its staging directory.")

    source_manifests: dict[str, dict] = {}
    source_files: list[Path] = []
    warmup_segments: list[Path] = []
    daily_segments: list[Path] = []
    empty_segments: list[dict] = []

    for day_number in range((TICK_START - WARMUP_START).days):
        day = WARMUP_START + timedelta(days=day_number)
        name = f"warmup_{day.isoformat()}"
        folder = STAGE / name
        manifest_path = folder / "market_data_manifest.json"
        partial = folder.with_name(folder.name + ".partial")
        if manifest_path.is_file():
            manifest = read_manifest(manifest_path)
            require_demo(manifest, name)
            source_manifests[name] = manifest
            source_files.extend([manifest_path, folder / "EURUSD_M15.csv"])
            if manifest["symbols"]["EURUSD"]["m15"]["count"]:
                warmup_segments.append(folder)
            else:
                empty_segments.append({
                    "segment": name,
                    "m15_count": 0,
                    "ticks_requested": False,
                    "status": "empty rates response recorded; no bars fabricated",
                })
        elif day == date(2026, 8, 29) and partial.is_dir():
            # This exact Saturday query returned an empty rates array before
            # the collector learned to record empty response intervals.
            stderr = STAGE / "logs" / f"{name}.stderr.log"
            if not stderr.is_file() or "M15 rates are empty" not in stderr.read_text(encoding="utf-8"):
                raise RuntimeError("Aug 29 empty-response evidence is missing; refusing to infer an empty interval.")
            empty_segments.append({
                "segment": name,
                "m15_count": 0,
                "ticks_requested": False,
                "status": "one bounded request returned an empty rates array; not retried",
            })
            source_files.append(stderr)
        else:
            raise FileNotFoundError(f"Missing warmup collection evidence for {day.isoformat()}.")

    sample_manifest_path = SAMPLE / "market_data_manifest.json"
    sample_manifest = read_manifest(sample_manifest_path)
    require_demo(sample_manifest, "validated Sep 8 sample")
    source_manifests["validated_sep8_sample"] = sample_manifest
    source_files.extend([
        sample_manifest_path,
        SAMPLE / "EURUSD_M15.csv",
        SAMPLE / "EURUSD_ticks.csv",
        SAMPLE / "market_data_integrity_report.json",
    ])

    # Daily Sep 1-7 rates are compared with the already-validated Sep 1-8 bars;
    # the old sample remains the authoritative copy for those dates.
    overlap_segment_names = [f"day_{(date(2026, 9, 1) + timedelta(days=i)).isoformat()}" for i in range(7)]
    overlap_rows: dict[str, dict] = {}
    for name in overlap_segment_names:
        folder = STAGE / name
        manifest_path = folder / "market_data_manifest.json"
        if not manifest_path.is_file():
            raise FileNotFoundError(f"Missing daily collection for {name}.")
        manifest = read_manifest(manifest_path)
        require_demo(manifest, name)
        if not manifest.get("ticks_requested"):
            raise RuntimeError(f"{name}: ticks were not requested.")
        source_manifests[name] = manifest
        source_files.extend([manifest_path, folder / "EURUSD_M15.csv", folder / "EURUSD_ticks.csv"])
        for row in read_rows(folder / "EURUSD_M15.csv"):
            stamp = parse_utc(row["time_utc"], f"{name} M15")
            overlap_rows[stamp.isoformat()] = row

    for day_number in range(8, (END_EXCLUSIVE - TICK_START).days):
        day = TICK_START + timedelta(days=day_number)
        if day == date(2026, 9, 8):
            continue
        name = f"day_{day.isoformat()}"
        folder = STAGE / name
        manifest_path = folder / "market_data_manifest.json"
        if not manifest_path.is_file():
            raise FileNotFoundError(f"Missing daily collection for {name}.")
        manifest = read_manifest(manifest_path)
        require_demo(manifest, name)
        if not manifest.get("ticks_requested"):
            raise RuntimeError(f"{name}: ticks were not requested.")
        source_manifests[name] = manifest
        source_files.extend([manifest_path, folder / "EURUSD_M15.csv", folder / "EURUSD_ticks.csv"])
        daily_segments.append(folder)

    base_rates = read_rows(SAMPLE / "EURUSD_M15.csv")
    base_by_time = {parse_utc(row["time_utc"], "validated M15").isoformat(): row for row in base_rates}
    duplicate_bar_count = 0
    differing_duplicate_bars = []
    compared_columns = ("Open", "High", "Low", "Close")
    for timestamp, row in overlap_rows.items():
        previous = base_by_time.get(timestamp)
        if previous is None:
            raise RuntimeError(f"Daily duplicate bar {timestamp} is absent from the validated sample.")
        duplicate_bar_count += 1
        if any(Decimal(row[column]) != Decimal(previous[column]) for column in compared_columns):
            differing_duplicate_bars.append(timestamp)
    if differing_duplicate_bars:
        raise RuntimeError(
            "Daily and validated M15 sources disagree; isolate these timestamps before backtesting: "
            + ", ".join(differing_duplicate_bars[:12])
        )

    all_rate_rows: list[tuple[datetime, dict[str, str], str]] = []
    for folder in warmup_segments:
        for row in read_rows(folder / "EURUSD_M15.csv"):
            all_rate_rows.append((parse_utc(row["time_utc"], folder.name), row, folder.name))
    for row in base_rates:
        all_rate_rows.append((parse_utc(row["time_utc"], "validated M15"), row, "validated_sep1_sep8_sample"))
    for folder in daily_segments:
        for row in read_rows(folder / "EURUSD_M15.csv"):
            all_rate_rows.append((parse_utc(row["time_utc"], folder.name), row, folder.name))
    all_rate_rows.sort(key=lambda item: item[0])

    rate_times = set()
    for stamp, row, source in all_rate_rows:
        if stamp.date() < WARMUP_START or stamp.date() >= END_EXCLUSIVE:
            raise RuntimeError(f"M15 timestamp outside requested range: {stamp.isoformat()} from {source}.")
        if stamp.minute % 15 or stamp.second or stamp.microsecond:
            raise RuntimeError(f"M15 timestamp is not aligned: {stamp.isoformat()}.")
        if stamp in rate_times:
            raise RuntimeError(f"Unreconciled duplicate M15 timestamp: {stamp.isoformat()}.")
        rate_times.add(stamp)
        epoch = int(stamp.timestamp())
        if int(row["time_epoch_s"]) != epoch:
            raise RuntimeError(f"M15 epoch mismatch at {stamp.isoformat()}.")
        if Decimal(row["High"]) < max(Decimal(row["Open"]), Decimal(row["Close"]), Decimal(row["Low"])):
            raise RuntimeError(f"Invalid M15 OHLC at {stamp.isoformat()}.")
        if Decimal(row["Low"]) > min(Decimal(row["Open"]), Decimal(row["Close"]), Decimal(row["High"])):
            raise RuntimeError(f"Invalid M15 OHLC at {stamp.isoformat()}.")

    day_rate_counts = Counter(stamp.date().isoformat() for stamp, _, _ in all_rate_rows)
    weekday_missing = [
        (WARMUP_START + timedelta(days=i)).isoformat()
        for i in range((END_EXCLUSIVE - WARMUP_START).days)
        if (WARMUP_START + timedelta(days=i)).weekday() < 5
        and day_rate_counts[(WARMUP_START + timedelta(days=i)).isoformat()] == 0
    ]

    partial = TARGET.with_name(TARGET.name + ".partial")
    partial.mkdir(parents=False, exist_ok=False)
    rates_path = partial / "EURUSD_M15.csv"
    rate_fields = list(base_rates[0].keys()) + ["source_sequence_fragment", "collection_segment"]
    rates_by_time: dict[datetime, dict] = {}
    with rates_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=rate_fields, extrasaction="ignore")
        writer.writeheader()
        for global_sequence, (stamp, row, source) in enumerate(all_rate_rows):
            record = dict(row)
            record["source_sequence_fragment"] = row.get("source_sequence", "")
            record["source_sequence"] = global_sequence
            record["collection_segment"] = source
            writer.writerow(record)
            rates_by_time[stamp] = {
                key: float(row[key]) for key in ("Open", "High", "Low", "Close")
            }

    tick_start_utc = datetime(2026, 9, 1, tzinfo=UTC)
    tick_end_utc = datetime(2026, 10, 1, tzinfo=UTC)
    tick_sources = [STAGE / f"day_{(TICK_START + timedelta(days=i)).isoformat()}/EURUSD_ticks.csv" for i in range(7)]
    tick_sources += [SAMPLE / "EURUSD_ticks.csv"]
    tick_sources += [folder / "EURUSD_ticks.csv" for folder in daily_segments]
    ticks_path = partial / "EURUSD_ticks.csv"
    first_tick = last_tick = None
    tick_count = duplicate_tick_timestamps = out_of_order_ticks = invalid_quotes = crossed_quotes = 0
    zero_spread_count = 0
    spread_values: list[float] = []
    bid_bars: dict[datetime, list[float]] = {}
    previous_tick = None
    tick_fields = [
        "time_utc", "time_epoch_s", "time_msc", "source_sequence",
        "source_sequence_fragment", "collection_segment", "bid", "ask",
        "last", "volume", "flags", "volume_real",
    ]
    with ticks_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=tick_fields, extrasaction="ignore")
        writer.writeheader()
        for source_path in tick_sources:
            if not source_path.is_file():
                raise FileNotFoundError(source_path)
            segment = source_path.parent.name
            with source_path.open("r", newline="", encoding="utf-8-sig") as source_handle:
                for row in csv.DictReader(source_handle):
                    stamp = parse_utc(row["time_utc"], f"{segment} ticks")
                    if stamp < tick_start_utc or stamp >= tick_end_utc:
                        raise RuntimeError(f"Tick outside requested half-open period: {stamp.isoformat()}.")
                    if previous_tick is not None and stamp < previous_tick:
                        out_of_order_ticks += 1
                        raise RuntimeError(f"Tick ordering regressed at {stamp.isoformat()}.")
                    if previous_tick == stamp:
                        duplicate_tick_timestamps += 1
                    previous_tick = stamp
                    bid, ask = float(row["bid"]), float(row["ask"])
                    if not math.isfinite(bid) or not math.isfinite(ask) or bid <= 0 or ask <= 0:
                        invalid_quotes += 1
                        raise RuntimeError(f"Invalid Bid/Ask at {stamp.isoformat()}.")
                    if ask < bid:
                        crossed_quotes += 1
                        raise RuntimeError(f"Crossed Bid/Ask at {stamp.isoformat()}.")
                    epoch_s, epoch_ms = int(row["time_epoch_s"]), int(row["time_msc"])
                    if epoch_s != int(stamp.timestamp()) or epoch_ms != int(stamp.timestamp() * 1000):
                        raise RuntimeError(f"Tick epoch/time_utc mismatch at {stamp.isoformat()}.")
                    spread = ask - bid
                    spread_values.append(spread)
                    if spread == 0:
                        zero_spread_count += 1
                    bar_open = stamp.replace(minute=(stamp.minute // 15) * 15, second=0, microsecond=0)
                    entry = bid_bars.get(bar_open)
                    if entry is None:
                        bid_bars[bar_open] = [bid, bid, bid, bid]
                    else:
                        entry[1] = max(entry[1], bid)
                        entry[2] = min(entry[2], bid)
                        entry[3] = bid

                    record = dict(row)
                    record["source_sequence_fragment"] = row.get("source_sequence", "")
                    record["source_sequence"] = tick_count
                    record["collection_segment"] = segment
                    writer.writerow(record)
                    first_tick = stamp if first_tick is None else min(first_tick, stamp)
                    last_tick = stamp if last_tick is None else max(last_tick, stamp)
                    tick_count += 1

    if not tick_count or first_tick is None or last_tick is None:
        raise RuntimeError("No EURUSD ticks were assembled for the September interval.")
    if not rate_times:
        raise RuntimeError("No M15 rates were assembled.")
    point = float(json.loads((ROOT / "backtesting" / "current_symbol_specs_demo_2026-11-15.json").read_text(encoding="utf-8"))["symbols"]["EURUSD"]["point"])
    tolerance = point * 0.5 + 1e-12
    # Use pandas' ceiling to avoid day/hour rollover arithmetic in the boundary.
    complete_first = pd.Timestamp(first_tick).ceil("15min").to_pydatetime()
    complete_end = pd.Timestamp(last_tick).floor("15min").to_pydatetime()
    compared_bars = 0
    missing_tick_bars = []
    ohlc_mismatches = []
    for bar_open in sorted(stamp for stamp in rate_times if complete_first <= stamp < complete_end):
        observed = bid_bars.get(bar_open)
        if observed is None:
            missing_tick_bars.append(bar_open.isoformat())
            continue
        expected = rates_by_time[bar_open]
        for label, actual, reference in zip(("Open", "High", "Low", "Close"), observed, (expected["Open"], expected["High"], expected["Low"], expected["Close"])):
            if abs(actual - reference) > tolerance:
                ohlc_mismatches.append({"time_utc": bar_open.isoformat(), "field": label, "ticks_bid": actual, "m15": reference, "difference": actual - reference})
        compared_bars += 1

    rates_frame = pd.read_csv(rates_path)
    rates_frame["time_utc"] = pd.to_datetime(rates_frame["time_utc"], utc=True)
    rates_frame.set_index("time_utc", inplace=True)
    features = add_indicators(rates_frame)
    indicator_columns = ["ema20", "ema50", "rsi", "macd", "macd_signal", "adx", "atr"]
    if set(indicator_columns).difference(features.columns):
        raise RuntimeError("Original indicator function omitted one or more required columns.")
    valid_indicators = features[indicator_columns].notna().all(axis=1)
    sep_start = pd.Timestamp("2026-09-01T00:00:00Z")
    valid_at_sep_start = bool(valid_indicators.loc[valid_indicators.index < sep_start].any())
    first_valid = features.index[valid_indicators].min() if valid_indicators.any() else None
    warmup_valid_count = int((valid_indicators & (features.index < sep_start)).sum())

    if weekday_missing:
        raise RuntimeError(f"M15 weekday gaps require isolation before backtest: {weekday_missing}.")
    if missing_tick_bars or ohlc_mismatches:
        raise RuntimeError(
            f"Tick/M15 mismatch: missing_tick_bars={len(missing_tick_bars)}, "
            f"ohlc_mismatches={len(ohlc_mismatches)}. No replay dataset promoted."
        )

    spread_array = np.asarray(spread_values, dtype=float)
    spread_stats = {
        "unit": "price",
        "point_size_current_reference": point,
        "count": int(len(spread_array)),
        "zero_count": zero_spread_count,
        "zero_percent": zero_spread_count / tick_count * 100.0,
        "min": float(spread_array.min()),
        "max": float(spread_array.max()),
        "mean": float(spread_array.mean()),
        "median": float(np.percentile(spread_array, 50)),
        "percentiles": {str(q): float(np.percentile(spread_array, q)) for q in (50, 75, 90, 95, 99)},
    }
    validation = {
        "m15_count": len(all_rate_rows),
        "m15_first_utc": min(rate_times).isoformat(),
        "m15_last_utc": max(rate_times).isoformat(),
        "m15_weekday_missing_dates": weekday_missing,
        "duplicate_m15_timestamps": 0,
        "overlap_daily_bars_compared": duplicate_bar_count,
        "overlap_daily_bars_with_ohlc_disagreement": len(differing_duplicate_bars),
        "ticks_count": tick_count,
        "ticks_first_utc": first_tick.isoformat(),
        "ticks_last_utc": last_tick.isoformat(),
        "ticks_duplicate_timestamps_preserved": duplicate_tick_timestamps,
        "ticks_out_of_order": out_of_order_ticks,
        "invalid_bid_ask": invalid_quotes,
        "crossed_bid_ask": crossed_quotes,
        "spread": spread_stats,
        "ticks_per_m15_bar_coverage": {
            "complete_bars_checked": compared_bars,
            "missing_tick_bars": len(missing_tick_bars),
            "ohlc_mismatches": len(ohlc_mismatches),
            "tolerance_price": tolerance,
            "source_price": "BID",
        },
        "warmup": {
            "all_required_indicators_valid_before_sep1": valid_at_sep_start,
            "valid_warmup_bars": warmup_valid_count,
            "first_valid_indicator_bar_utc": first_valid.isoformat() if first_valid is not None else None,
        },
        "empty_intervals": empty_segments,
        "no_synthetic_bars_or_ticks": True,
        "timestamp_policy": "preserve original epoch fields; UTC timestamps parsed with explicit offsets; no GMT offset applied",
    }
    manifest = {
        "dataset": TARGET.name,
        "account_server": "ICMarketsSC-Demo",
        "account_type": "DEMO",
        "symbol": "EURUSD",
        "timeframe": "M15",
        "m15_range_start_utc": "2026-08-25T00:00:00+00:00",
        "m15_range_end_utc_exclusive": "2026-10-01T00:00:00+00:00",
        "ticks_range_start_utc": "2026-09-01T00:00:00+00:00",
        "ticks_range_end_utc_exclusive": "2026-10-01T00:00:00+00:00",
        "bar_price_source": "BID",
        "execution_quotes": {"BUY_entry": "ASK", "SELL_entry": "BID", "BUY_exit": "BID", "SELL_exit": "ASK"},
        "source_time_transform": "raw MT5 epochs retained; UTC is derived directly without GMT+2/GMT+3 adjustment",
        "source_manifest_hashes": {name: hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest() for name, payload in source_manifests.items()},
        "input_file_hashes": {str(path.relative_to(ROOT)).replace("\\", "/"): sha256(path) for path in sorted(set(source_files)) if path.is_file()},
        "daily_segments": {
            name: {
                "m15_count": payload.get("symbols", {}).get("EURUSD", {}).get("m15", {}).get("count"),
                "tick_count": payload.get("symbols", {}).get("EURUSD", {}).get("ticks", {}).get("count"),
                "empty_m15_chunks": payload.get("symbols", {}).get("EURUSD", {}).get("m15", {}).get("empty_chunks"),
                "empty_tick_chunks": payload.get("symbols", {}).get("EURUSD", {}).get("ticks", {}).get("empty_chunks"),
            }
            for name, payload in source_manifests.items()
        },
        "validation_file": "market_data_validation.json",
        "prepared_at_utc": datetime.now(UTC).isoformat(),
    }
    (partial / "market_data_validation.json").write_text(json.dumps(validation, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (partial / "market_data_manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(partial, TARGET)
    print(json.dumps({"output_directory": str(TARGET.relative_to(ROOT)).replace("\\", "/"), "validation": validation}, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
