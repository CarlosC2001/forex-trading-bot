import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd

import mt5_data


class Mt5TimestampNormalizationTests(unittest.TestCase):
    @staticmethod
    def _rate(epoch):
        return {
            "time": int(epoch),
            "open": 1.1000,
            "high": 1.1010,
            "low": 1.0990,
            "close": 1.1005,
            "tick_volume": 100,
            "spread": 2,
            "real_volume": 0,
        }

    def _query(
        self,
        now,
        offset_hours,
        raw_epochs,
        *,
        server="ICMarketsSC-Demo",
        tick_age_seconds=0,
        tick_msc_override=None,
    ):
        offset_seconds = offset_hours * 3600
        tick_msc = tick_msc_override
        if tick_msc is None:
            tick_msc = int(
                (now.timestamp() + offset_seconds - tick_age_seconds) * 1000
            )
        tick = SimpleNamespace(time_msc=tick_msc)
        rates = [self._rate(epoch) for epoch in raw_epochs]
        info = SimpleNamespace(visible=True)

        class FixedDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return now if tz is None else now.astimezone(tz)

        with patch.object(mt5_data.mt5, "symbol_info", return_value=info), patch.object(
            mt5_data.mt5, "symbol_info_tick", return_value=tick
        ), patch.object(
            mt5_data.mt5,
            "account_info",
            return_value=SimpleNamespace(server=server),
        ), patch.object(
            mt5_data.mt5, "copy_rates_from_pos", return_value=rates
        ) as copy_rates, patch.object(mt5_data, "datetime", FixedDateTime):
            frame = mt5_data.get_mt5_dataframe("EURUSD", "15m", len(rates))
        return frame, copy_rates

    @staticmethod
    def _current_open(now):
        epoch = int(now.timestamp())
        return epoch // mt5_data.M15_SECONDS * mt5_data.M15_SECONDS

    def test_gmt_plus_2_normalizes_and_selects_last_closed_m15(self):
        now = datetime(2026, 2, 10, 12, 7, tzinfo=timezone.utc)
        current_open = self._current_open(now)
        frame, _ = self._query(
            now,
            2,
            [current_open - 900 + 7200, current_open + 7200],
        )

        self.assertEqual(frame.index[-1], pd.Timestamp(current_open, unit="s", tz="UTC"))
        self.assertEqual(frame.index[-2], pd.Timestamp(current_open - 900, unit="s", tz="UTC"))
        self.assertEqual(str(frame.index.tz), "UTC")

    def test_gmt_plus_3_normalizes_without_fixed_two_hour_offset(self):
        now = datetime(2026, 8, 10, 12, 7, tzinfo=timezone.utc)
        current_open = self._current_open(now)
        frame, _ = self._query(
            now,
            3,
            [current_open - 900 + 10800, current_open + 10800],
        )

        self.assertEqual(frame.index[-2], pd.Timestamp(current_open - 900, unit="s", tz="UTC"))
        self.assertEqual(frame.index[-1], pd.Timestamp(current_open, unit="s", tz="UTC"))

    def test_zero_offset_is_accepted_without_broker_timezone_assumption(self):
        now = datetime(2026, 11, 10, 12, 7, tzinfo=timezone.utc)
        current_open = self._current_open(now)
        frame, _ = self._query(
            now,
            0,
            [current_open - 900, current_open],
            server="UtcDemo",
        )

        self.assertEqual(frame.index[-2], pd.Timestamp(current_open - 900, unit="s", tz="UTC"))
        self.assertEqual(frame.index[-1], pd.Timestamp(current_open, unit="s", tz="UTC"))

    def test_stale_and_invalid_ticks_return_no_signal_data(self):
        now = datetime(2026, 11, 10, 12, 7, tzinfo=timezone.utc)
        current_open = self._current_open(now)
        current_rates = [current_open - 900 + 7200, current_open + 7200]

        stale, stale_copy = self._query(
            now, 2, current_rates, tick_age_seconds=121
        )
        invalid, invalid_copy = self._query(
            now, 2, current_rates, tick_msc_override=0
        )
        nonfinite, nonfinite_copy = self._query(
            now, 2, current_rates, tick_msc_override=float("nan")
        )

        self.assertTrue(stale.empty)
        self.assertTrue(invalid.empty)
        self.assertTrue(nonfinite.empty)
        stale_copy.assert_not_called()
        invalid_copy.assert_not_called()
        nonfinite_copy.assert_not_called()

    def test_nonzero_offset_from_unrecognized_server_is_rejected(self):
        now = datetime(2026, 11, 10, 12, 7, tzinfo=timezone.utc)
        current_open = self._current_open(now)
        frame, copy_rates = self._query(
            now,
            2,
            [current_open - 900 + 7200, current_open + 7200],
            server="OtherBroker-Demo",
        )

        self.assertTrue(frame.empty)
        copy_rates.assert_not_called()

    def test_future_bars_are_removed_and_current_closed_pair_is_preserved(self):
        now = datetime(2026, 11, 10, 12, 7, tzinfo=timezone.utc)
        current_open = self._current_open(now)
        frame, _ = self._query(
            now,
            3,
            [
                current_open - 900 + 10800,
                current_open + 10800,
                current_open + 900 + 10800,
            ],
        )

        self.assertEqual(len(frame), 2)
        self.assertLessEqual(frame.index.max(), pd.Timestamp(now))
        self.assertEqual(frame.index[-2], pd.Timestamp(current_open - 900, unit="s", tz="UTC"))
        self.assertEqual(frame.index[-1], pd.Timestamp(current_open, unit="s", tz="UTC"))

    def test_history_crossing_spring_or_autumn_dst_transition_is_omitted(self):
        transitions = (
            # IC server changes from GMT+2 to GMT+3 on the US spring date.
            (datetime(2026, 3, 10, 12, 7, tzinfo=timezone.utc), 3, 2, datetime(2026, 3, 8, 10, tzinfo=timezone.utc)),
            # IC server changes from GMT+3 to GMT+2 on the US autumn date.
            (datetime(2026, 11, 3, 12, 7, tzinfo=timezone.utc), 2, 3, datetime(2026, 11, 1, 10, tzinfo=timezone.utc)),
        )
        for now, current_offset, old_offset, transition_time in transitions:
            with self.subTest(transition=transition_time.date()):
                current_open = self._current_open(now)
                prior_date = (transition_time - timedelta(days=1)).date()
                raw_epochs = [
                    datetime(
                        prior_date.year,
                        prior_date.month,
                        prior_date.day,
                        12,
                        tzinfo=timezone.utc,
                    ).timestamp() + old_offset * 3600,
                    transition_time.timestamp() + current_offset * 3600,
                    current_open + current_offset * 3600,
                ]
                frame, _ = self._query(now, current_offset, raw_epochs)
                self.assertTrue(frame.empty)

    def test_dataframe_shape_and_signal_candle_identity_remain_stable(self):
        now = datetime(2026, 11, 10, 12, 7, tzinfo=timezone.utc)
        current_open = self._current_open(now)
        raw_epochs = [current_open - 1800 + 7200, current_open - 900 + 7200, current_open + 7200]
        first, _ = self._query(now, 2, raw_epochs)
        second, _ = self._query(now, 2, raw_epochs)

        self.assertEqual(list(first.columns[:4]), ["Open", "High", "Low", "Close"])
        self.assertEqual(
            list(first.columns[4:]), ["Volume", "SpreadPoints", "RealVolume"]
        )
        self.assertEqual(str(first.index.tz), "UTC")
        self.assertEqual(len(first.index), len(set(first.index)))
        # main.py persists this UTC ISO string as the signal_state candle identity.
        first_identity = first.index[-2].isoformat()
        second_identity = second.index[-2].isoformat()
        self.assertTrue(first_identity.endswith("+00:00"))
        self.assertEqual(first_identity, second_identity)


if __name__ == "__main__":
    unittest.main()
