"""Validate one daily EURUSD MT5 collection without altering source data."""

from __future__ import annotations

import argparse
import json
import math
import os
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd


POINT_PRICE = 0.00001
PIP_PRICE = 0.0001
OHLC_TOLERANCE = POINT_PRICE / 2 + 1e-12


def _atomic_json(path: Path, payload: dict) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(temporary, path)


def _read_utc_column(frame: pd.DataFrame, name: str, errors: list[str]) -> pd.Series:
    if name not in frame.columns:
        errors.append(f"Missing timestamp column {name}.")
        return pd.Series(dtype="datetime64[ns, UTC]")
    raw = frame[name].astype(str)
    aware_utc = raw.str.endswith("+00:00") | raw.str.endswith("Z")
    if not bool(aware_utc.all()):
        errors.append(f"{name} contains timestamps without an explicit UTC offset.")
    # Older pandas releases infer one exact timestamp format from the first row.
    # Add zero fractional seconds where omitted so mixed whole-second and
    # millisecond ISO timestamps parse consistently without changing their time.
    normalized = raw.where(
        raw.str.contains(r"\.\d+(?:\+00:00|Z)$"),
        raw.str.replace(r"(\+00:00|Z)$", r".000000\1", regex=True),
    )
    values = pd.to_datetime(normalized, utc=True, errors="coerce")
    if values.isna().any():
        errors.append(f"{name} contains unparseable timestamps.")
    return values


def _manifest_record(manifest: dict, kind: str) -> dict:
    return manifest.get("symbols", {}).get("EURUSD", {}).get(kind, {})


def validate(day_dir: Path, expected_date: date) -> dict:
    errors: list[str] = []
    warnings: list[str] = []
    manifest_path = day_dir / "market_data_manifest.json"
    rates_path = day_dir / "EURUSD_M15.csv"
    ticks_path = day_dir / "EURUSD_ticks.csv"
    if not day_dir.is_dir():
        errors.append(f"Daily output directory is missing: {day_dir}")
    if not manifest_path.is_file() or not rates_path.is_file() or not ticks_path.is_file():
        errors.append("Manifest or one of the two CSV files is missing.")
        manifest = {}
        rates = pd.DataFrame()
        ticks = pd.DataFrame()
    else:
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            rates = pd.read_csv(rates_path)
            ticks = pd.read_csv(ticks_path)
        except Exception as exc:
            errors.append(f"Manifest/CSV cannot be read: {type(exc).__name__}: {exc}")
            manifest = {}
            rates = pd.DataFrame()
            ticks = pd.DataFrame()

    start = datetime.combine(expected_date, time.min, tzinfo=timezone.utc)
    end = start + timedelta(days=1)
    start_iso = start.isoformat()
    end_iso = end.isoformat()
    if manifest:
        if manifest.get("account_server") != "ICMarketsSC-Demo" or manifest.get("account_type") != "DEMO":
            errors.append("Manifest account identity is not ICMarketsSC-Demo DEMO.")
        if manifest.get("range_start_utc") != start_iso or manifest.get("range_end_utc_exclusive") != end_iso:
            errors.append("Manifest range differs from the requested UTC day.")
        if not manifest.get("ticks_requested"):
            errors.append("Bid/Ask ticks were not requested.")
        if manifest.get("timestamp_transform") != "time/time_msc are preserved; UTC is derived from the MT5 epoch without a server offset":
            warnings.append("Manifest timestamp transform differs from the expected direct-epoch UTC policy.")

    rate_count, tick_count = len(rates), len(ticks)
    rates_info = _manifest_record(manifest, "m15")
    ticks_info = _manifest_record(manifest, "ticks")
    if rates_info and rates_info.get("count") != rate_count:
        errors.append("M15 row count differs from the manifest.")
    if ticks_info and ticks_info.get("count") != tick_count:
        errors.append("Tick row count differs from the manifest.")

    is_weekend = expected_date.weekday() >= 5
    if rate_count == 0 and tick_count == 0:
        if is_weekend:
            status = "no_quotes_weekend"
            warnings.append("No quotes returned; no bars or ticks were fabricated.")
        else:
            status = "empty_weekday"
            errors.append("No M15 bars or ticks returned for a weekday.")
    else:
        status = "valid"

    rate_times = _read_utc_column(rates, "time_utc", errors) if rate_count else pd.Series(dtype="datetime64[ns, UTC]")
    tick_times = _read_utc_column(ticks, "time_utc", errors) if tick_count else pd.Series(dtype="datetime64[ns, UTC]")
    rate_outside = int(((rate_times < pd.Timestamp(start)) | (rate_times >= pd.Timestamp(end))).sum()) if rate_count else 0
    tick_outside = int(((tick_times < pd.Timestamp(start)) | (tick_times >= pd.Timestamp(end))).sum()) if tick_count else 0
    if rate_outside or tick_outside:
        errors.append(f"Rows outside requested UTC day: M15={rate_outside}, ticks={tick_outside}.")

    rate_order_violations = int((rate_times.diff().dropna() < pd.Timedelta(0)).sum()) if rate_count else 0
    tick_order_violations = int((tick_times.diff().dropna() < pd.Timedelta(0)).sum()) if tick_count else 0
    if rate_order_violations or tick_order_violations:
        errors.append(f"Source timestamps out of order: M15={rate_order_violations}, ticks={tick_order_violations}.")

    rate_complete_duplicates = int(rates.duplicated().sum()) if rate_count else 0
    tick_complete_duplicates = int(ticks.duplicated().sum()) if tick_count else 0
    if rate_complete_duplicates or tick_complete_duplicates:
        warnings.append(
            f"Complete duplicate rows preserved: M15={rate_complete_duplicates}, ticks={tick_complete_duplicates}."
        )

    if rate_count:
        if rate_times.duplicated().any():
            errors.append("M15 timestamps are duplicated.")
        if "time_epoch_s" in rates.columns:
            epoch_times = pd.to_datetime(pd.to_numeric(rates["time_epoch_s"], errors="coerce"), unit="s", utc=True, errors="coerce")
            if epoch_times.isna().any() or not epoch_times.reset_index(drop=True).equals(rate_times.reset_index(drop=True)):
                errors.append("M15 UTC timestamps do not match the original epoch seconds.")
        for column in ("Open", "High", "Low", "Close"):
            if column not in rates.columns or pd.to_numeric(rates[column], errors="coerce").isna().any():
                errors.append(f"M15 OHLC column {column} is missing or invalid.")
        if all(column in rates.columns for column in ("Open", "High", "Low", "Close")):
            ohlc = rates[["Open", "High", "Low", "Close"]].apply(pd.to_numeric, errors="coerce")
            invalid_ohlc = (
                (ohlc <= 0).any(axis=1)
                | (ohlc["High"] < ohlc[["Open", "Close", "Low"]].max(axis=1))
                | (ohlc["Low"] > ohlc[["Open", "Close", "High"]].min(axis=1))
            )
            if invalid_ohlc.any():
                errors.append(f"Invalid M15 OHLC rows: {int(invalid_ohlc.sum())}.")

    if tick_count:
        for column in ("bid", "ask"):
            if column not in ticks.columns or pd.to_numeric(ticks[column], errors="coerce").isna().any():
                errors.append(f"Tick {column} column is missing or invalid.")
        if "time_msc" in ticks.columns:
            epoch_times = pd.to_datetime(pd.to_numeric(ticks["time_msc"], errors="coerce"), unit="ms", utc=True, errors="coerce")
            if epoch_times.isna().any() or not epoch_times.reset_index(drop=True).equals(tick_times.reset_index(drop=True)):
                errors.append("Tick UTC timestamps do not match the original time_msc epochs.")
        if "source_sequence" in ticks.columns:
            sequence = pd.to_numeric(ticks["source_sequence"], errors="coerce")
            if sequence.isna().any() or sequence.duplicated().any():
                errors.append("Tick source_sequence is missing or duplicated.")
            elif tick_times.diff().dropna().lt(pd.Timedelta(0)).any():
                errors.append("Tick source_sequence is not in chronological order.")
        bid = pd.to_numeric(ticks.get("bid", pd.Series(dtype=float)), errors="coerce")
        ask = pd.to_numeric(ticks.get("ask", pd.Series(dtype=float)), errors="coerce")
        invalid_quotes = bid.isna() | ask.isna() | (bid <= 0) | (ask <= 0) | (ask < bid)
        invalid_quote_count = int(invalid_quotes.sum())
        if invalid_quote_count:
            errors.append(f"Invalid or crossed Bid/Ask quotes: {invalid_quote_count}.")
        spreads = (ask - bid).loc[~invalid_quotes]
        spread_summary = {}
        if not spreads.empty:
            spread_summary = {
                "min_price": float(spreads.min()),
                "median_price": float(spreads.median()),
                "mean_price": float(spreads.mean()),
                "p95_price": float(spreads.quantile(0.95)),
                "p99_price": float(spreads.quantile(0.99)),
                "max_price": float(spreads.max()),
                "zero_count": int((spreads == 0).sum()),
                "zero_percent": float((spreads == 0).mean() * 100),
                "reference_point_price": POINT_PRICE,
                "min_points": float(spreads.min() / POINT_PRICE),
                "median_points": float(spreads.median() / POINT_PRICE),
                "mean_points": float(spreads.mean() / POINT_PRICE),
                "p95_points": float(spreads.quantile(0.95) / POINT_PRICE),
                "p99_points": float(spreads.quantile(0.99) / POINT_PRICE),
                "max_points": float(spreads.max() / POINT_PRICE),
                "mean_pips": float(spreads.mean() / PIP_PRICE),
                "unit_note": "EURUSD quote-point/pip conventions; not a historical broker cost specification",
            }
        max_gap_seconds = None
        gaps_over_15m = 0
        long_gap_intervals: list[dict] = []
        if tick_count > 1:
            gap_seconds = tick_times.diff().dt.total_seconds().dropna()
            max_gap_seconds = float(gap_seconds.max())
            long_gap_indices = gap_seconds.index[gap_seconds > 900]
            gaps_over_15m = int(len(long_gap_indices))
            for index in long_gap_indices[:20]:
                long_gap_intervals.append({
                    "from_utc": tick_times.iloc[index - 1].isoformat(),
                    "to_utc": tick_times.iloc[index].isoformat(),
                    "duration_seconds": float(gap_seconds.iloc[index - 1]),
                })
            if long_gap_intervals:
                warnings.append(f"Tick gaps longer than 15 minutes: {gaps_over_15m}; max={max_gap_seconds:.3f}s.")
    else:
        invalid_quote_count = 0
        spread_summary = {}
        max_gap_seconds = None
        gaps_over_15m = 0
        long_gap_intervals = []

    expected_grid = pd.date_range(start=start, end=end - timedelta(minutes=15), freq="15min", tz="UTC")
    missing_bar_opens: list[str] = []
    if rate_count:
        actual_grid = pd.DatetimeIndex(rate_times)
        missing_bar_opens = [value.isoformat() for value in expected_grid.difference(actual_grid)]
        if missing_bar_opens:
            warnings.append(f"Missing M15 grid bars: {len(missing_bar_opens)}; preserved without synthesis.")
        if not is_weekend and rate_count not in (0, 96):
            warnings.append(f"Weekday returned {rate_count} M15 bars instead of the usual 96; session coverage needs review.")
    if (rate_count == 0) != (tick_count == 0):
        errors.append(f"M15/tick availability differs: M15={rate_count}, ticks={tick_count}.")

    ohlc_checked = 0
    ohlc_missing_tick_bars = 0
    ohlc_mismatches: list[dict] = []
    if rate_count and tick_count and not errors:
        ordered_ticks = ticks.copy()
        ordered_ticks["_time_utc"] = tick_times
        first_tick, last_tick = tick_times.iloc[0], tick_times.iloc[-1]
        first_full = first_tick if first_tick == first_tick.floor("15min") else first_tick.ceil("15min")
        end_full = last_tick.floor("15min")
        overlapping = rates.copy()
        overlapping["_time_utc"] = rate_times
        overlapping = overlapping.loc[
            (overlapping["_time_utc"] >= first_full) & (overlapping["_time_utc"] < end_full)
        ]
        tick_window = ordered_ticks.loc[
            (ordered_ticks["_time_utc"] >= first_full) & (ordered_ticks["_time_utc"] < end_full)
        ].copy()
        tick_window["_bar_open"] = tick_window["_time_utc"].dt.floor("15min")
        if "source_sequence" in tick_window.columns:
            tick_window = tick_window.sort_values("source_sequence", kind="stable")
        grouped = {key: frame for key, frame in tick_window.groupby("_bar_open", sort=True)}
        for _, bar in overlapping.iterrows():
            bar_open = bar["_time_utc"]
            frame = grouped.get(bar_open)
            if frame is None or frame.empty:
                ohlc_missing_tick_bars += 1
                continue
            prices = pd.to_numeric(frame["bid"], errors="coerce").to_numpy(dtype=float)
            if not np.isfinite(prices).all() or (prices <= 0).any():
                errors.append(f"Invalid Bid values while reconstructing {bar_open.isoformat()}.")
                continue
            actual = (float(prices[0]), float(prices.max()), float(prices.min()), float(prices[-1]))
            reference = tuple(float(bar[column]) for column in ("Open", "High", "Low", "Close"))
            differences = [abs(left - right) for left, right in zip(actual, reference)]
            ohlc_checked += 1
            if max(differences) > OHLC_TOLERANCE:
                ohlc_mismatches.append(
                    {"bar_open_utc": bar_open.isoformat(), "max_difference_price": max(differences)}
                )
        if ohlc_missing_tick_bars:
            warnings.append(f"Complete overlapping M15 bars without Bid ticks: {ohlc_missing_tick_bars}.")
        if ohlc_mismatches:
            warnings.append(f"Bid tick reconstruction differs from M15 OHLC in {len(ohlc_mismatches)} bars.")
        if not ohlc_checked:
            warnings.append("No complete M15 bars overlap the tick coverage; OHLC correspondence is unverified.")
    elif rate_count and tick_count and errors:
        warnings.append("OHLC comparison skipped because timestamp/quote validation failed.")

    if not is_weekend and rate_count and tick_count == 0:
        errors.append("Weekday has M15 bars but no Bid/Ask ticks for execution-grade data.")

    report = {
        "expected_date_utc": expected_date.isoformat(),
        "requested_interval_utc_half_open": [start_iso, end_iso],
        "server": manifest.get("account_server"),
        "account_type": manifest.get("account_type"),
        "m15": {
            "count": rate_count,
            "first_utc": rate_times.iloc[0].isoformat() if rate_count and not rate_times.isna().any() else None,
            "last_utc": rate_times.iloc[-1].isoformat() if rate_count and not rate_times.isna().any() else None,
            "out_of_range_rows": rate_outside,
            "out_of_order_steps": rate_order_violations,
            "complete_duplicate_rows": rate_complete_duplicates,
            "missing_grid_bars": len(missing_bar_opens),
            "missing_grid_bar_opens_utc": missing_bar_opens,
        },
        "ticks": {
            "count": tick_count,
            "first_utc": tick_times.iloc[0].isoformat() if tick_count and not tick_times.isna().any() else None,
            "last_utc": tick_times.iloc[-1].isoformat() if tick_count and not tick_times.isna().any() else None,
            "out_of_range_rows": tick_outside,
            "out_of_order_steps": tick_order_violations,
            "complete_duplicate_rows": tick_complete_duplicates,
            "invalid_bid_ask_rows": invalid_quote_count,
            "gaps_over_15_minutes": gaps_over_15m,
            "max_gap_seconds": max_gap_seconds,
            "long_gap_intervals_first_20": long_gap_intervals,
            "spread": spread_summary,
        },
        "ohlc_bid_tick_comparison": {
            "bars_compared": ohlc_checked,
            "bars_without_ticks": ohlc_missing_tick_bars,
            "mismatch_count": len(ohlc_mismatches),
            "mismatches_first_20": ohlc_mismatches[:20],
            "tolerance_price": OHLC_TOLERANCE,
            "bar_price_source": "BID",
        },
        "timestamp_policy": "Preserve source epochs; parse UTC explicitly; apply no GMT+2/GMT+3 offset.",
        "synthetic_data_added": False,
        "status": status if not errors else "invalid",
        "errors": errors,
        "warnings": warnings,
        "validated_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    _atomic_json(day_dir / "market_data_validation.json", report)
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--day-dir", required=True, type=Path)
    parser.add_argument("--expected-date", required=True, type=date.fromisoformat)
    args = parser.parse_args()
    result = validate(args.day_dir, args.expected_date)
    print(json.dumps(result, separators=(",", ":"), sort_keys=True))
    return 2 if result["status"] == "invalid" else 0


if __name__ == "__main__":
    raise SystemExit(main())
