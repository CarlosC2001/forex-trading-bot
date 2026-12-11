from __future__ import annotations

import importlib.util
import inspect
import json
import math
import struct
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from tarea50_tick_compare import (
    NTP_EPOCH_DELTA,
    TickDeduplicator,
    compare_history_windows,
    decode_ntp_response,
    identify_tick_matches,
    query_independent_utc,
    require_aware_utc_reference,
    replay_saved_history_windows,
    serialize_original_tick,
    validate_demo_identity,
)
from mt5_data import calibrate_live_tick_timestamp


UTC = timezone.utc
SERVER = "ICMarketsSC-Demo"


def make_tick(now: datetime, *, offset_hours: int = 0, time_delta_seconds: float = 0.0):
    epoch_ms = int((now.timestamp() + offset_hours * 3600 + time_delta_seconds) * 1000)
    return SimpleNamespace(time=epoch_ms // 1000, time_msc=epoch_ms,
                           bid=1.12345, ask=1.12356, flags=6)


class FakeMT5:
    ACCOUNT_TRADE_MODE_DEMO = 0
    COPY_TICKS_ALL = 3

    def __init__(self, rows=None, error=(1, "fake read error")):
        self.rows = rows
        self.error = error
        self.calls = []
        self.forbidden_called = False
        self.raise_on_query = None

    def copy_ticks_range(self, symbol, start, end, flags):
        self.calls.append((symbol, start, end, flags))
        if self.raise_on_query is not None:
            raise self.raise_on_query
        return self.rows

    def last_error(self):
        return self.error

    def __getattr__(self, name):
        if name in {"order_send", "order_check", "positions_get", "orders_get"}:
            self.forbidden_called = True
            raise AssertionError(f"forbidden API accessed: {name}")
        raise AttributeError(name)


class Tarea50Tests(unittest.TestCase):
    def test_authorized_demo_identity_is_boolean_only(self):
        cfg = SimpleNamespace(EXPECTED_ACCOUNT_LOGIN=123456, EXPECTED_SERVER=SERVER)
        mt5 = SimpleNamespace(ACCOUNT_TRADE_MODE_DEMO=0)
        account = SimpleNamespace(login=123456, server=SERVER, trade_mode=0)
        result = validate_demo_identity(account, SimpleNamespace(connected=True), cfg, mt5)
        self.assertTrue(result["authorized_demo_ready"])
        self.assertNotIn("login", result)
        self.assertNotIn("server", result)

    def test_wrong_or_real_account_is_rejected(self):
        cfg = SimpleNamespace(EXPECTED_ACCOUNT_LOGIN=123456, EXPECTED_SERVER=SERVER)
        mt5 = SimpleNamespace(ACCOUNT_TRADE_MODE_DEMO=0)
        wrong = SimpleNamespace(login=654321, server=SERVER, trade_mode=0)
        real = SimpleNamespace(login=123456, server=SERVER, trade_mode=1)
        self.assertFalse(validate_demo_identity(wrong, SimpleNamespace(connected=True), cfg, mt5)["authorized_demo_ready"])
        self.assertFalse(validate_demo_identity(real, SimpleNamespace(connected=True), cfg, mt5)["authorized_demo_ready"])

    def test_live_zero_offset_calibrates(self):
        now = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)
        result = calibrate_live_tick_timestamp(make_tick(now), now, "EURUSD", SERVER)
        self.assertIsNotNone(result)
        self.assertEqual(result["offset_hours"], 0)

    def test_live_plus_two_offset_calibrates_and_preserves_raw_epoch(self):
        now = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)
        tick = make_tick(now, offset_hours=2)
        result = calibrate_live_tick_timestamp(tick, now, "EURUSD", SERVER)
        self.assertIsNotNone(result)
        self.assertEqual(result["offset_hours"], 2)
        self.assertEqual(result["raw_time_msc"], tick.time_msc)
        self.assertAlmostEqual(result["effective_utc_epoch"], now.timestamp(), delta=1)

    def test_incoherent_seconds_and_milliseconds_are_rejected(self):
        now = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)
        tick = make_tick(now)
        tick.time += 1
        self.assertIsNone(calibrate_live_tick_timestamp(tick, now, "EURUSD", SERVER))

    def test_unsupported_live_offset_is_rejected(self):
        now = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)
        self.assertIsNone(calibrate_live_tick_timestamp(make_tick(now, offset_hours=1), now, "EURUSD", SERVER))

    def test_repeated_tick_is_ignored_and_backwards_tick_rejected(self):
        now = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)
        tick = make_tick(now)
        seen = TickDeduplicator()
        self.assertTrue(seen.accept(tick))
        self.assertFalse(seen.accept(tick))
        tick.time_msc -= 1
        with self.assertRaises(ValueError):
            seen.accept(tick)

    def test_exact_historical_tick_match(self):
        target = {"time": 1_800_000_000, "time_msc": 1_800_000_000_123,
                  "bid": 1.12345, "ask": 1.12356, "flags": 6, "tick_size": 0.00001}
        rows = [{**target}, {**target, "time_msc": target["time_msc"] + 1}]
        result = identify_tick_matches(rows, target)
        self.assertEqual(result["exact_match_count"], 1)
        self.assertEqual(result["time_msc_exact_match_count"], 1)
        self.assertEqual(result["quote_and_flags_match_count"], 2)
        self.assertEqual(result["prices_equal_after_tick_size_quantization_count"], 2)
        self.assertTrue(result["ambiguous_quote_fingerprint"])

    def test_no_historical_tick_match(self):
        target = {"time": 10, "time_msc": 10_000, "bid": 1.2, "ask": 1.3, "flags": 1}
        result = identify_tick_matches([{"time": 10, "time_msc": 10_001, "bid": 1.21, "ask": 1.31, "flags": 1}], target)
        self.assertEqual(result["exact_match_count"], 0)

    def test_history_windows_are_aware_and_small_and_do_not_retry(self):
        target = {"time": 1_800_000_000, "time_msc": 1_800_000_000_000,
                  "bid": 1.2, "ask": 1.3, "flags": 3}
        api = FakeMT5(rows=[])
        result = compare_history_windows(api, symbol="EURUSD", target=target,
                                         raw_epoch=1_800_007_200.0,
                                         calibrated_utc_epoch=1_800_000_000.0,
                                         flags=api.COPY_TICKS_ALL, radius_seconds=8.0)
        self.assertEqual(len(api.calls), 2)
        for _, start, end, _ in api.calls:
            self.assertIs(start.tzinfo, UTC)
            self.assertIs(end.tzinfo, UTC)
            self.assertLessEqual((end - start).total_seconds(), 16)
        self.assertFalse(api.forbidden_called)
        self.assertFalse(result["A_calibrated_utc"]["automatic_retry"])
        self.assertTrue(result["A_calibrated_utc"]["empty_result_error_may_be_stale"])

    def test_raw_history_rows_are_saved_with_decomposed_match_metrics(self):
        target = {"time": 1_800_000_000, "time_msc": 1_800_000_000_000,
                  "calibrated_time_msc": 1_800_000_000_000,
                  "bid": 1.20000, "ask": 1.20010, "flags": 6, "tick_size": 0.00001}
        rows = [
            {"time": 1_800_000_000, "time_msc": 1_800_000_000_000, "bid": 1.2, "ask": 1.2001,
             "last": 0.0, "volume": 0, "flags": 6, "volume_real": 0.0},
            {"time": 1_800_000_000, "time_msc": 1_800_000_000_100, "bid": 1.2, "ask": 1.2001,
             "last": 0.0, "volume": 0, "flags": 4, "volume_real": 0.0},
            {"time": 1_800_000_000, "time_msc": 1_800_000_000_200, "bid": 1.20001, "ask": 1.20011,
             "last": 0.0, "volume": 0, "flags": 6, "volume_real": 0.0},
        ]
        api = FakeMT5(rows=rows)
        with tempfile.TemporaryDirectory() as tmp:
            result = compare_history_windows(
                api, symbol="EURUSD", target=target,
                raw_epoch=1_800_007_200, calibrated_utc_epoch=1_800_000_000,
                flags=api.COPY_TICKS_ALL, tick_size=0.00001, point=0.00001,
                output_dir=Path(tmp),
            )
            window = result["A_calibrated_utc"]
            raw_path = Path(tmp) / window["raw_ticks_file"]
            saved = [json.loads(line) for line in raw_path.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(saved), 3)
            self.assertEqual(saved[0]["original"]["time_msc"], target["time_msc"])
            self.assertEqual(window["time_msc_min"], target["time_msc"])
            self.assertEqual(window["time_msc_max"], target["time_msc"] + 200)
            self.assertEqual(window["matches"]["time_msc_exact_match_count"], 1)
            self.assertEqual(window["matches"]["bid_ask_exact_match_count"], 2)
            self.assertEqual(window["matches"]["quote_and_flags_match_count"], 1)
            self.assertEqual(window["matches"]["strict_full_match_count"], 1)
            self.assertEqual(window["matches"]["prices_equal_after_tick_size_quantization_count"], 2)
            self.assertEqual(window["within_requested_window_literal_utc_count"], 3)
            self.assertIsNotNone(window["call_started_system_utc"])
            self.assertIsNotNone(window["call_finished_system_utc"])

    def test_tick_serializer_keeps_original_mqltick_fields(self):
        row = {"time": 123, "time_msc": 123456, "bid": 1.1, "ask": 1.2,
               "last": 0.0, "volume": 9, "flags": 6, "volume_real": 9.5}
        self.assertEqual(serialize_original_tick(row), row)

    def test_saved_window_replay_uses_exact_original_utc_bounds_and_saves_rows(self):
        tick_time = 1_800_000_000.0
        report = {
            "task": "TAREA 50",
            "status": "completed",
            "selected_live_tick": {
                "time": int(tick_time + 7200),
                "time_msc": int((tick_time + 7200) * 1000),
                "bid": 1.2,
                "ask": 1.2001,
                "flags": 6,
                "calibrated_utc": datetime.fromtimestamp(tick_time, UTC).isoformat(),
            },
            "history_windows": {
                "A_calibrated_utc": {
                    "start_utc": datetime.fromtimestamp(tick_time - 8, UTC).isoformat(),
                    "end_utc": datetime.fromtimestamp(tick_time + 8, UTC).isoformat(),
                },
                "B_raw_epoch_as_utc": {
                    "start_utc": datetime.fromtimestamp(tick_time + 7200 - 8, UTC).isoformat(),
                    "end_utc": datetime.fromtimestamp(tick_time + 7200 + 8, UTC).isoformat(),
                },
            },
        }
        row = {"time": int(tick_time), "time_msc": int(tick_time * 1000), "bid": 1.2,
               "ask": 1.2001, "last": 0.0, "volume": 0, "flags": 6, "volume_real": 0.0}
        api = FakeMT5(rows=[row])
        with tempfile.TemporaryDirectory() as tmp:
            allowed_root = Path(tmp) / "tarea50_runs"
            source_dir = allowed_root / "old_run"
            output_dir = allowed_root / "new_run"
            source_dir.mkdir(parents=True)
            output_dir.mkdir(parents=True)
            source_path = source_dir / "report.json"
            source_path.write_text(json.dumps(report), encoding="utf-8")
            result = replay_saved_history_windows(
                api,
                source_report_path=source_path,
                allowed_root=allowed_root,
                output_dir=output_dir,
                tick_size=0.00001,
                point=0.00001,
            )
            self.assertEqual(len(api.calls), 2)
            self.assertEqual(api.calls[0][1].isoformat(), report["history_windows"]["A_calibrated_utc"]["start_utc"])
            self.assertEqual(api.calls[0][2].isoformat(), report["history_windows"]["A_calibrated_utc"]["end_utc"])
            self.assertEqual(api.calls[1][1].isoformat(), report["history_windows"]["B_raw_epoch_as_utc"]["start_utc"])
            self.assertTrue(result["history_windows"]["A_calibrated_utc"]["replayed_saved_bounds"])
            self.assertEqual(result["history_windows"]["A_calibrated_utc"]["matches"]["quote_and_flags_match_count"], 1)
            self.assertEqual(result["history_windows"]["A_calibrated_utc"]["matches"]["strict_full_match_count"], 0)
            raw_lines = (output_dir / "replay_window_A_raw_ticks.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(json.loads(raw_lines[0])["original"]["time_msc"], row["time_msc"])

    def test_saved_window_replay_rejects_report_outside_evidence_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "approved"
            root.mkdir()
            outside = Path(tmp) / "outside.json"
            outside.write_text("{}", encoding="utf-8")
            api = FakeMT5(rows=[])
            with self.assertRaises(ValueError):
                replay_saved_history_windows(api, source_report_path=outside, allowed_root=root,
                                             output_dir=root / "output", tick_size=None, point=None)
            self.assertEqual(api.calls, [])

    def test_copy_ticks_error_is_recorded_without_retry(self):
        target = {"time": 1_800_000_000, "time_msc": 1_800_000_000_000,
                  "bid": 1.2, "ask": 1.3, "flags": 3}
        api = FakeMT5(rows=None, error=(-1, "history error"))
        result = compare_history_windows(api, symbol="EURUSD", target=target,
                                         raw_epoch=1_800_000_000,
                                         calibrated_utc_epoch=1_800_000_000,
                                         flags=api.COPY_TICKS_ALL)
        self.assertEqual(len(api.calls), 1)  # The two hypotheses share the same UTC window.
        self.assertFalse(result["A_calibrated_utc"]["query_ok"])
        self.assertEqual(result["A_calibrated_utc"]["last_error"], (-1, "history error"))
        self.assertFalse(api.forbidden_called)

    def test_copy_ticks_exception_is_recorded_without_retry(self):
        target = {"time": 1_800_000_000, "time_msc": 1_800_000_000_000,
                  "bid": 1.2, "ask": 1.3, "flags": 3}
        api = FakeMT5(rows=[])
        api.raise_on_query = TimeoutError("mock MT5 history timeout")
        result = compare_history_windows(api, symbol="EURUSD", target=target,
                                         raw_epoch=1_800_007_200,
                                         calibrated_utc_epoch=1_800_000_000,
                                         flags=api.COPY_TICKS_ALL)
        self.assertEqual(len(api.calls), 2)
        self.assertFalse(result["A_calibrated_utc"]["query_ok"])
        self.assertEqual(result["A_calibrated_utc"]["exception_type"], "TimeoutError")
        self.assertFalse(result["A_calibrated_utc"]["automatic_retry"])

    def test_naive_or_missing_independent_reference_fails_closed(self):
        with self.assertRaises(ValueError):
            require_aware_utc_reference(None)
        with self.assertRaises(ValueError):
            require_aware_utc_reference(datetime(2026, 11, 18, 12, 0))

    def test_independent_utc_query_failure_fails_closed(self):
        class BrokenSocket:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def settimeout(self, _timeout):
                pass

            def sendto(self, _packet, _address):
                pass

            def recvfrom(self, _size):
                raise TimeoutError("mock NTP timeout")

        class FakeSocketModule:
            AF_INET = 2
            SOCK_DGRAM = 2

            @staticmethod
            def socket(_family, _kind):
                return BrokenSocket()

        with self.assertRaises(TimeoutError):
            query_independent_utc(socket_module=FakeSocketModule)

    def test_ntp_response_parser_and_invalid_reference_packet(self):
        packet = bytearray(48)
        packet[0] = 0x24  # VN=4, server mode.
        packet[1] = 2
        ntp_seconds = int(datetime(2026, 11, 18, tzinfo=UTC).timestamp()) + NTP_EPOCH_DELTA
        struct.pack_into("!II", packet, 40, ntp_seconds, 0)
        epoch, stratum, mode = decode_ntp_response(bytes(packet))
        self.assertEqual(stratum, 2)
        self.assertEqual(mode, 4)
        self.assertAlmostEqual(epoch, datetime(2026, 11, 18, tzinfo=UTC).timestamp(), delta=1)
        with self.assertRaises(ValueError):
            decode_ntp_response(b"bad")

    def test_probe_source_has_no_order_mutation_calls(self):
        source = Path(__file__).with_name("tarea50_tick_compare.py").read_text(encoding="utf-8")
        self.assertNotIn(".order_send(", source)
        self.assertNotIn(".order_check(", source)
        self.assertNotIn(".positions_get(", source)
        self.assertNotIn(".orders_get(", source)


if __name__ == "__main__":
    unittest.main(verbosity=2)
