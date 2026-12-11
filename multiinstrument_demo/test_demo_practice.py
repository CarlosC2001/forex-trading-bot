import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from demo_practice import assess
from practice_preflight import inspect_profile, SYMBOLS


class PracticeTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 26, 12, tzinfo=timezone.utc)
        self.account = SimpleNamespace(login=123, server="ICMarketsSC-Demo", currency="USD", trade_mode=0,
                                       trade_allowed=True, trade_expert=True, margin_free=100)
        self.api = SimpleNamespace(ACCOUNT_TRADE_MODE_DEMO=0, ORDER_TYPE_BUY=0, ORDER_TYPE_SELL=1,
            account_info=lambda: self.account,
            terminal_info=lambda: SimpleNamespace(connected=True, trade_allowed=True, tradeapi_disabled=False),
            order_calc_margin=lambda *a: 10)
        self.info = SimpleNamespace(name="GBPUSD", visible=True, select=True, volume_min=.01, volume_max=10, volume_step=.01)
        self.tick = SimpleNamespace(bid=1.3, ask=1.3001)
        start, end = self.now-timedelta(hours=1), self.now+timedelta(hours=2)
        self.cal = dict(server="ICMarketsSC-Demo", symbol="GBPUSD", source="mock", verified_at_utc=start,
                        valid_from_utc=start, valid_until_utc=end, periods_utc=[[start,end,"open"]], rollovers_utc=[])
        self.kw = dict(expected_login=123, namespace_ok=True, symbol="GBPUSD", direction="BUY", tick=self.tick,
                       info=self.info, calendar=self.cal, now=self.now, max_spread=.001, positions=(), orders=())

    def test_demo_only_partial_not_authorization(self):
        self.assertFalse(assess(self.api, **self.kw)["may_send_order"])
        self.account.trade_mode = 2
        with self.assertRaises(PermissionError): assess(self.api, **self.kw)

    def test_wrong_login(self):
        self.account.login = 456
        with self.assertRaises(PermissionError): assess(self.api, **self.kw)

    def test_minimum_and_step(self):
        self.info.volume_min = .1
        with self.assertRaisesRegex(ValueError, "volume"): assess(self.api, **self.kw)

    def test_duplicate_and_max_positions(self):
        self.kw["positions"] = [SimpleNamespace(symbol="GBPUSD")]
        with self.assertRaisesRegex(ValueError, "exposure"): assess(self.api, **self.kw)
        self.kw["positions"] = [SimpleNamespace(symbol="OTHER")] * 3
        with self.assertRaisesRegex(ValueError, "exposure"): assess(self.api, **self.kw)

    def test_closed_session(self):
        self.cal["periods_utc"][0][2] = "holiday"
        with self.assertRaisesRegex(ValueError, "market_closed"): assess(self.api, **self.kw)

    def test_margin_missing(self):
        self.api.order_calc_margin = lambda *a: None
        with self.assertRaisesRegex(ValueError, "margin"): assess(self.api, **self.kw)

    def test_preflight_never_authorizes_even_if_profile_entries_enabled(self):
        profile = {"server": "ICMarketsSC-Demo", "symbols": {
            symbol: {"analyze": True, "entries": True, "calendar": None} for symbol in SYMBOLS}}
        report = inspect_profile(profile, self.now)
        self.assertFalse(report["may_send_orders"])
        self.assertTrue(all(not item["order_permission"] for item in report["symbols"].values()))


if __name__ == "__main__": unittest.main()
