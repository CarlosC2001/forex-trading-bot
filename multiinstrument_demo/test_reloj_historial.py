"""Pruebas OFFLINE con mocks del validador. No importa MetaTrader5 ni config."""
from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from deal_history_clock import HistoryClock, measure_offsets, raw_deal_time
from diagnostico_preflight_offline import audit

UTC = timezone.utc
NOW = datetime(2026, 11, 25, 13, 50, tzinfo=UTC)
BASE = NOW.replace(hour=0, minute=0, second=0)


def proof():
    return {
        "version": 1, "server": "ICMarketsSC-Demo", "authorized_namespace": "namespace-test",
        "verified_at_utc": (NOW - timedelta(minutes=2)).isoformat(),
        "expires_at_utc": (NOW + timedelta(hours=1)).isoformat(),
        "utc_reference": {"source": "NTP:test", "observed_at_utc":
                          (NOW - timedelta(minutes=2)).isoformat(), "round_trip_seconds": 0.15},
        "segments": [{"valid_from_utc": BASE.isoformat(), "valid_until_utc":
                      (NOW + timedelta(hours=2)).isoformat(), "query_offset_hours": 2,
                      "deal_offset_hours": 2, "query_source": "test-anchor-query", "deal_source": "test-anchor-deal"}],
    }


class DummyAPI:
    def __init__(self, deal, query_offset_hours=2):
        self.deal = deal
        self.query_offset_hours = query_offset_hours
    def history_deals_get(self, start, end):
        event = raw_deal_time(self.deal) + timedelta(hours=self.query_offset_hours-2)
        return [self.deal] if start <= event <= end else []


class ValidationTests(unittest.TestCase):
    def clock(self, evidence=None, now=NOW):
        return HistoryClock(evidence if evidence is not None else proof(), now,
                            server="ICMarketsSC-Demo", namespace="namespace-test")

    def test_no_evidence_rejected(self):
        with self.assertRaises(ValueError):
            HistoryClock(None, NOW, server="ICMarketsSC-Demo", namespace="namespace-test")

    def test_daily_window_structure_accepted_as_format_only(self):
        self.assertEqual(len(self.clock().windows(BASE, NOW)), 1)

    def test_wrong_server_rejected(self):
        e = proof(); e["server"] = "Other"
        with self.assertRaises(ValueError): self.clock(e)

    def test_wrong_namespace_rejected(self):
        e = proof(); e["authorized_namespace"] = "Other"
        with self.assertRaises(ValueError): self.clock(e)

    def test_expired_reference_rejected(self):
        e = proof(); e["expires_at_utc"] = (NOW - timedelta(seconds=1)).isoformat()
        with self.assertRaises(ValueError): self.clock(e)

    def test_late_verified_time_rejected(self):
        e = proof(); e["verified_at_utc"] = (NOW + timedelta(seconds=1)).isoformat()
        with self.assertRaises(ValueError): self.clock(e)

    def test_gap_in_daily_window_rejected(self):
        e = proof(); e["segments"][0]["valid_from_utc"] = (BASE + timedelta(hours=1)).isoformat()
        with self.assertRaises(ValueError): self.clock(e).windows(BASE, NOW)

    def test_segment_order_overlap_rejected(self):
        e = proof(); second = copy.deepcopy(e["segments"][0]); second["valid_from_utc"] = (BASE + timedelta(hours=1)).isoformat()
        e["segments"].append(second)
        with self.assertRaises(ValueError): self.clock(e)

    def test_unsupported_offset_rejected(self):
        e = proof(); e["segments"][0]["deal_offset_hours"] = 5
        with self.assertRaises(ValueError): self.clock(e)

    def test_gmt3_normalizes_only_attested_segment(self):
        e = proof(); e["segments"][0]["deal_offset_hours"] = 3
        ms = int((NOW + timedelta(hours=3)).timestamp() * 1000)
        self.assertEqual(self.clock(e).normalize(SimpleNamespace(time=ms // 1000, time_msc=ms)), NOW)

    def test_fall_back_overlap_is_ambiguous(self):
        e = proof()
        boundary = BASE + timedelta(hours=5)
        first = e["segments"][0]
        first["valid_until_utc"] = boundary.isoformat()
        first["deal_offset_hours"] = 3
        second = copy.deepcopy(first)
        second["valid_from_utc"] = boundary.isoformat()
        second["valid_until_utc"] = (NOW + timedelta(hours=2)).isoformat()
        second["deal_offset_hours"] = 2
        e["segments"].append(second)
        with self.assertRaisesRegex(ValueError, "ambigua"):
            self.clock(e).windows(boundary - timedelta(minutes=1), boundary + timedelta(minutes=1))

    def test_unproven_source_rejected(self):
        e = proof(); e["segments"][0]["deal_source"] = ""
        with self.assertRaises(ValueError): self.clock(e)

    def test_end_past_expiry_rejected(self):
        with self.assertRaises(ValueError): self.clock().windows(BASE, NOW + timedelta(hours=2))

    def test_raw_deal_msc_second_mismatch_rejected(self):
        with self.assertRaises(ValueError): raw_deal_time(SimpleNamespace(time=1,time_msc=3000))

    def test_matched_historical_anchor_two_hours(self):
        utc = datetime(2026, 11, 24, 1, 0, 2, 583000, tzinfo=UTC)
        ms = int((utc + timedelta(hours=2)).timestamp() * 1000)
        deal = SimpleNamespace(time=ms//1000, time_msc=ms, ticket=14,
                               position_id=18, order=19, symbol="GBPUSD",
                               entry=0, type=0, volume=0.01, price=1.30411)
        result = measure_offsets(DummyAPI(deal), deal,
                                 utc-timedelta(milliseconds=100), utc+timedelta(milliseconds=100), read_clock=lambda: NOW)
        self.assertEqual((result["query_offset_hours"], result["deal_offset_hours"]), (2, 2))

    def test_historical_anchor_does_not_certify_current_day(self):
        e = proof(); e["segments"][0]["valid_from_utc"] = "2026-11-24T00:00:00+00:00"
        e["segments"][0]["valid_until_utc"] = "2026-11-25T00:00:00+00:00"
        with self.assertRaises(ValueError): self.clock(e).windows(BASE, NOW)

    def test_empty_history_is_only_usable_with_prior_coverage_evidence(self):
        api = SimpleNamespace(DEAL_TYPE_BALANCE=2, DEAL_TYPE_CREDIT=3, DEAL_TYPE_BONUS=4,
                              history_deals_get=lambda start, end: ())
        self.assertEqual(list(self.clock().trading_deals(api, BASE, NOW)), [])
        with self.assertRaises(ValueError):
            HistoryClock(None, NOW, server="ICMarketsSC-Demo", namespace="namespace-test")

    def test_unavailable_history_rejects_daily_pl(self):
        api = SimpleNamespace(DEAL_TYPE_BALANCE=2, DEAL_TYPE_CREDIT=3, DEAL_TYPE_BONUS=4,
                              history_deals_get=lambda start, end: None)
        with self.assertRaisesRegex(ValueError, "P/L diario"):
            list(self.clock().trading_deals(api, BASE, NOW))

    def test_millisecond_endpoints_are_filtered_exactly(self):
        start = BASE + timedelta(hours=1, milliseconds=123)
        end = start + timedelta(seconds=1, milliseconds=500)
        def deal(ticket, at):
            raw_ms = int((at + timedelta(hours=2)).timestamp() * 1000)
            return SimpleNamespace(ticket=ticket, time=raw_ms // 1000, time_msc=raw_ms,
                                   type=0, profit=-1.0, commission=0.0, swap=0.0, fee=0.0)
        rows = [deal(1, start - timedelta(milliseconds=1)), deal(2, start),
                deal(3, end), deal(4, end + timedelta(milliseconds=1))]
        api = SimpleNamespace(DEAL_TYPE_BALANCE=2, DEAL_TYPE_CREDIT=3, DEAL_TYPE_BONUS=4,
                              history_deals_get=lambda begin, finish: rows)
        self.assertEqual([row.ticket for row in self.clock().trading_deals(api, start, end)], [2, 3])

    def test_conflicting_duplicate_deal_is_not_accepted(self):
        raw_ms = int((NOW + timedelta(hours=2)).timestamp() * 1000)
        row = SimpleNamespace(ticket=1, time=raw_ms // 1000, time_msc=raw_ms,
                              type=0, profit=-1.0, commission=0.0, swap=0.0, fee=0.0)
        conflicting = copy.copy(row); conflicting.profit = -2.0
        api = SimpleNamespace(DEAL_TYPE_BALANCE=2, DEAL_TYPE_CREDIT=3, DEAL_TYPE_BONUS=4,
                              history_deals_get=lambda begin, finish: [row, conflicting])
        with self.assertRaisesRegex(ValueError, "contradictorio"):
            list(self.clock().trading_deals(api, BASE, NOW))

    def test_offline_report_blocks_null_and_five_symbols(self):
        p = {"server": "ICMarketsSC-Demo", "authorized_namespace": "namespace-test", "deal_clock": None,
             "symbols": {s: {"analyze": True, "entries": False, "calendar": None,
                               "costs": None, "swap_snapshot": None, "entry_slippage_points": None,
                               "stop_slippage_points": None}
                         for s in ("EURUSD", "GBPUSD", "USDJPY", "XAUUSD", "BTCUSD")}}
        with tempfile.TemporaryDirectory() as d:
            target = Path(d)
            (target / "demo_sessions.py").write_bytes((ROOT / "demo_sessions.py").read_bytes())
            (target / "deal_history_clock.py").write_bytes((ROOT / "deal_history_clock.py").read_bytes())
            path = target / "profile.json"; path.write_text(json.dumps(p), encoding="utf-8")
            before = path.read_bytes()
            report = audit(path, NOW)
            self.assertEqual(report["deal_clock"], "BLOCKED")
            self.assertEqual(len(report["symbols"]), 5)
            self.assertEqual(before, path.read_bytes())
            self.assertFalse(report["safe_to_activate"])


if __name__ == "__main__": unittest.main(verbosity=2)
