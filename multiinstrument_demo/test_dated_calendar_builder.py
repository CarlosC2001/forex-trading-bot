"""Offline calendar-construction tests. No MT5 connection or order API."""
from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from dated_calendar_builder import build_dated_calendar
from demo_sessions import CalendarError, dated_rollovers, session_kind


UTC = timezone.utc
NOW = datetime(2026, 11, 25, 12, tzinfo=UTC)
SERVER = "ICMarketsSC-Demo"


def calendar(offset=2, *, verified=NOW):
    # The daily break and rollover are explicit records.  This fixture does
    # not claim that any broker uses it outside this dated example.
    return build_dated_calendar(
        server=SERVER, symbol="GBPUSD", source="mock direct MT5 specification + exception notice",
        verified_at_utc=verified.isoformat(),
        valid_from_server="2026-11-24T00:01:00", valid_until_server="2026-11-26T00:01:00",
        offset_hours=offset,
        periods_server=(
            ("2026-11-24T00:01:00", "2026-11-24T23:59:00", "open"),
            ("2026-11-24T23:59:00", "2026-11-25T00:01:00", "daily_break"),
            ("2026-11-25T00:01:00", "2026-11-25T23:59:00", "open"),
            ("2026-11-25T23:59:00", "2026-11-26T00:01:00", "daily_break"),
        ),
        rollovers_server=(("2026-11-25T00:00:00", 1),),
        verify_at_utc=NOW,
    )


class DatedCalendarBuilderTests(unittest.TestCase):
    def test_gmt2_converts_server_midnight_and_daily_break(self):
        value = calendar(2)
        self.assertEqual(value["valid_from_utc"], "2026-11-23T22:01:00+00:00")
        self.assertEqual(value["periods_utc"][1][2], "daily_break")
        self.assertEqual(session_kind(value, datetime(2026, 11, 25, 21, 59, tzinfo=UTC)), "daily_break")

    def test_gmt3_is_explicit_and_not_reused_as_gmt2(self):
        value = calendar(3)
        self.assertEqual(value["valid_from_utc"], "2026-11-23T21:01:00+00:00")
        self.assertNotEqual(value["valid_from_utc"], calendar(2)["valid_from_utc"])

    def test_weekend_or_holiday_period_must_be_explicit_and_contiguous(self):
        checked = datetime(2026, 11, 26, 12, tzinfo=UTC)
        value = build_dated_calendar(
            server=SERVER, symbol="XAUUSD", source="mock direct MT5 holiday schedule",
            verified_at_utc=checked.isoformat(), valid_from_server="2026-11-26T00:00:00",
            valid_until_server="2026-11-27T00:00:00", offset_hours=2,
            periods_server=(("2026-11-26T00:00:00", "2026-11-27T00:00:00", "holiday"),),
            rollovers_server=(), verify_at_utc=checked,
        )
        self.assertEqual(session_kind(value, datetime(2026, 11, 26, 12, tzinfo=UTC)), "holiday")

    def test_triple_rollover_preserves_explicit_units(self):
        value = build_dated_calendar(
            server=SERVER, symbol="GBPUSD", source="mock MT5 Wednesday triple record",
            verified_at_utc=NOW.isoformat(), valid_from_server="2026-11-24T00:01:00",
            valid_until_server="2026-11-26T00:01:00", offset_hours=2,
            periods_server=(("2026-11-24T00:01:00", "2026-11-26T00:01:00", "open"),),
            rollovers_server=(("2026-11-25T00:00:00", 3),), verify_at_utc=NOW,
        )
        events = dated_rollovers(value["rollovers_utc"], datetime(2026, 11, 24, 21, 59, tzinfo=UTC),
                                 datetime(2026, 11, 25, 22, tzinfo=UTC))
        self.assertEqual(events["weighted_units"], 3)

    def test_unverified_offset_and_empty_source_fail_closed(self):
        with self.assertRaisesRegex(ValueError, "offset"):
            calendar(0)
        with self.assertRaisesRegex(ValueError, "source"):
            build_dated_calendar(server=SERVER, symbol="GBPUSD", source="", verified_at_utc=NOW.isoformat(),
                                 valid_from_server="2026-11-24T00:01:00", valid_until_server="2026-11-25T00:01:00",
                                 offset_hours=2, periods_server=(), rollovers_server=(), verify_at_utc=NOW)

    def test_stale_evidence_is_rejected_by_the_real_parser(self):
        with self.assertRaisesRegex(CalendarError, "stale"):
            calendar(verified=NOW - timedelta(hours=25))


if __name__ == "__main__":
    unittest.main(verbosity=2)
