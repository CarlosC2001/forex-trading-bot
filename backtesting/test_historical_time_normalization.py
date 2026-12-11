from __future__ import annotations

import csv
import hashlib
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from historical_time_normalization import (
    TimeNormalizationError,
    collect_large_tick_gaps,
    estimate_utc_from_mt5_epoch,
    estimate_row_timestamp,
    normalize_csv_sources,
    summarize_session_boundaries,
    validate_rate_tick_pair,
)


UTC = timezone.utc
SERVER = "ICMarketsSC-Demo"
SYMBOL = "EURUSD"


def _epoch_ms(text: str) -> int:
    return int(datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp() * 1000)


def _epoch_s(text: str) -> int:
    return int(datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp())


def _estimate(epoch: int, unit: str):
    return estimate_utc_from_mt5_epoch(epoch, unit=unit, server=SERVER, symbol=SYMBOL)


def _normalize(sources, destination, *, kind):
    return normalize_csv_sources(
        sources, destination, kind=kind, server=SERVER, symbol=SYMBOL
    )


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, object]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


class HistoricalTimeNormalizationTests(unittest.TestCase):
    def test_summer_server_offset_is_three_hours(self):
        result = _estimate(_epoch_ms("2026-07-03T23:56:00.000Z"), "ms")
        self.assertEqual(result.server_utc_offset_hours, 3)
        self.assertEqual(result.estimated_utc, "2026-07-03T20:56:00.000Z")
        self.assertEqual(result.status, "provisional_offset_applied")

    def test_standard_time_server_offset_is_two_hours(self):
        result = _estimate(_epoch_ms("2026-11-06T23:56:00.000Z"), "ms")
        self.assertEqual(result.server_utc_offset_hours, 2)
        self.assertEqual(result.estimated_utc, "2026-11-06T21:56:00.000Z")

    def test_both_seasonal_transition_dates_are_ambiguous(self):
        for value in ("2026-03-08T12:00:00.000Z", "2026-11-01T12:00:00.000Z"):
            with self.subTest(value=value):
                result = _estimate(_epoch_ms(value), "ms")
                self.assertIsNone(result.estimated_utc)
                self.assertIsNone(result.server_utc_offset_hours)
                self.assertEqual(result.status, "ambiguous_transition_date")

    def test_does_not_extrapolate_to_other_years(self):
        result = _estimate(_epoch_ms("2027-07-03T23:56:00.000Z"), "ms")
        self.assertIsNone(result.estimated_utc)
        self.assertEqual(result.status, "unsupported_date")

    def test_daily_and_monthly_boundary_roll_back_calendar_date(self):
        daily = _estimate(_epoch_s("2026-07-06T00:01:00Z"), "s")
        monthly = _estimate(_epoch_s("2026-08-01T00:00:00Z"), "s")
        self.assertEqual(daily.estimated_utc, "2026-07-05T21:01:00Z")
        self.assertEqual(monthly.estimated_utc, "2026-07-31T21:00:00Z")

    def test_rates_and_ticks_apply_same_offset_to_same_wall_time(self):
        rates = _estimate(_epoch_s("2026-10-30T23:45:00Z"), "s")
        ticks = _estimate(_epoch_ms("2026-10-30T23:45:00.000Z"), "ms")
        self.assertEqual(rates.estimated_utc, "2026-10-30T20:45:00Z")
        self.assertEqual(ticks.estimated_utc, "2026-10-30T20:45:00.000Z")

    def test_change_weekend_remains_chronological_with_one_hour_dst_delta(self):
        before = _estimate(_epoch_ms("2026-10-30T23:56:57.923Z"), "ms")
        after = _estimate(_epoch_ms("2026-11-02T00:00:01.317Z"), "ms")
        self.assertEqual(before.estimated_utc, "2026-10-30T20:56:57.923Z")
        self.assertEqual(after.estimated_utc, "2026-11-01T22:00:01.317Z")
        before_dt = datetime.fromisoformat(before.estimated_utc.replace("Z", "+00:00"))
        after_dt = datetime.fromisoformat(after.estimated_utc.replace("Z", "+00:00"))
        self.assertGreater(after_dt, before_dt)
        self.assertEqual((after_dt - before_dt).total_seconds(), 49 * 3600 + 3 * 60 + 3.394)

    def test_epoch_mismatch_is_rejected(self):
        row = {
            "time_utc": "2026-10-30T23:45:00+00:00",
            "time_epoch_s": str(_epoch_s("2026-10-30T23:30:00Z")),
        }
        with self.assertRaises(TimeNormalizationError):
            estimate_row_timestamp(row, "rates", server=SERVER, symbol=SYMBOL)

    def test_rejects_other_server_or_symbol(self):
        with self.assertRaises(TimeNormalizationError):
            estimate_utc_from_mt5_epoch(
                _epoch_s("2026-07-03T23:00:00Z"), unit="s", server="Other-Demo", symbol=SYMBOL
            )
        with self.assertRaises(TimeNormalizationError):
            estimate_utc_from_mt5_epoch(
                _epoch_s("2026-07-03T23:00:00Z"), unit="s", server=SERVER, symbol="GBPUSD"
            )

    def test_derived_view_preserves_source_timestamp_and_epochs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "ticks.csv"
            output = root / "derived.csv"
            epoch = _epoch_ms("2026-07-03T23:45:01.123Z")
            row = {
                "time_utc": "2026-07-03T23:45:01.123000+00:00",
                "time_epoch_s": str(epoch // 1000),
                "time_msc": str(epoch),
                "bid": "1.10000",
                "ask": "1.10010",
            }
            _write_csv(source, list(row), [row])
            before = hashlib.sha256(source.read_bytes()).hexdigest()
            _normalize([source], output, kind="ticks")
            after = hashlib.sha256(source.read_bytes()).hexdigest()
            self.assertEqual(before, after)
            with output.open(newline="", encoding="utf-8") as handle:
                derived = next(csv.DictReader(handle))
            self.assertEqual(derived["time_utc"], row["time_utc"])
            self.assertEqual(derived["time_utc_raw"], row["time_utc"])
            self.assertEqual(derived["time_epoch_s"], row["time_epoch_s"])
            self.assertEqual(derived["time_msc"], row["time_msc"])
            self.assertEqual(derived["time_utc_estimated"], "2026-07-03T20:45:01.123Z")

    def test_ohlc_tick_match_survives_same_temporal_transform(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            rates_source = root / "rates.csv"
            ticks_source = root / "ticks.csv"
            rate_epoch = _epoch_s("2026-10-30T23:45:00Z")
            rate_row = {
                "time_utc": "2026-10-30T23:45:00+00:00",
                "time_epoch_s": str(rate_epoch),
                "Open": "1.10000",
                "High": "1.10030",
                "Low": "1.09990",
                "Close": "1.10020",
            }
            warmup_bar = {
                "time_utc": "2026-10-30T23:30:00+00:00",
                "time_epoch_s": str(_epoch_s("2026-10-30T23:30:00Z")),
                "Open": "1.09980",
                "High": "1.10000",
                "Low": "1.09970",
                "Close": "1.09990",
            }
            tick_times = [
                "2026-10-30T23:45:01.000Z",
                "2026-10-30T23:48:00.000Z",
                "2026-10-30T23:52:00.000Z",
                "2026-10-30T23:59:59.000Z",
            ]
            bids = ["1.10000", "1.10030", "1.09990", "1.10020"]
            tick_rows = []
            for index, (time_text, bid) in enumerate(zip(tick_times, bids)):
                epoch_ms = _epoch_ms(time_text)
                tick_rows.append({
                    "time_utc": datetime.fromtimestamp(epoch_ms / 1000, UTC).isoformat(),
                    "time_epoch_s": str(epoch_ms // 1000),
                    "time_msc": str(epoch_ms),
                    "source_sequence": str(index),
                    "bid": bid,
                    "ask": str(DecimalPlus(bid, "0.00010")),
                })
            _write_csv(rates_source, list(rate_row), [warmup_bar, rate_row])
            _write_csv(ticks_source, list(tick_rows[0]), tick_rows)
            rates_derived = root / "rates_derived.csv"
            ticks_derived = root / "ticks_derived.csv"
            _normalize([rates_source], rates_derived, kind="rates")
            _normalize([ticks_source], ticks_derived, kind="ticks")
            validation = validate_rate_tick_pair(rates_derived, ticks_derived)
            self.assertEqual(validation["status"], "valid")
            self.assertEqual(validation["ticks_compared_bars"], 1)
            self.assertEqual(validation["m15_bars_outside_tick_coverage"], 1)
            self.assertEqual(validation["ohlc_mismatch_count_reported"], 0)

    def test_weekend_gap_is_not_filled_or_classified_as_intraday(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "ticks.csv"
            rows = []
            for time_text, bid in (
                ("2026-10-30T23:56:57.923Z", "1.10000"),
                ("2026-11-02T00:00:01.317Z", "1.10010"),
            ):
                epoch_ms = _epoch_ms(time_text)
                rows.append({
                    "time_utc": datetime.fromtimestamp(epoch_ms / 1000, UTC).isoformat(),
                    "time_epoch_s": str(epoch_ms // 1000),
                    "time_msc": str(epoch_ms),
                    "bid": bid,
                    "ask": "1.10100",
                })
            _write_csv(source, list(rows[0]), rows)
            derived = root / "derived.csv"
            _normalize([source], derived, kind="ticks")
            gaps = collect_large_tick_gaps(derived)
            self.assertEqual(len(gaps), 1)
            self.assertEqual(gaps[0]["duration_seconds"], 176583.394)
            self.assertEqual(gaps[0]["classification"], "weekend_or_scheduled_closure_candidate")

    def test_weekly_close_and_open_align_to_documented_server_clock(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "ticks.csv"
            rows = []
            for time_text, bid in (
                ("2026-10-30T23:56:59.973Z", "1.10000"),
                ("2026-11-02T00:00:01.317Z", "1.10010"),
            ):
                epoch_ms = _epoch_ms(time_text)
                rows.append({
                    "time_utc": datetime.fromtimestamp(epoch_ms / 1000, UTC).isoformat(),
                    "time_epoch_s": str(epoch_ms // 1000),
                    "time_msc": str(epoch_ms),
                    "bid": bid,
                    "ask": "1.10100",
                })
            _write_csv(source, list(rows[0]), rows)
            derived = root / "derived.csv"
            _normalize([source], derived, kind="ticks")
            summary = summarize_session_boundaries(derived)
            self.assertEqual(summary["friday_close_comparison"]["count"], 1)
            self.assertEqual(summary["friday_close_comparison"]["median_seconds_from_schedule"], -0.027)
            self.assertEqual(summary["monday_open_comparison"]["count"], 1)
            self.assertEqual(summary["monday_open_comparison"]["median_seconds_from_schedule"], -58.683)


def DecimalPlus(left: str, right: str) -> str:
    return format(float(left) + float(right), ".5f")


if __name__ == "__main__":
    unittest.main()
