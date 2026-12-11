"""Pruebas estrictamente aisladas, sin MetaTrader5 ni comunicaciones externas."""
import json
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS
from unittest.mock import Mock
from diagnosticar_deal_clock_actual import collect, raw_time, reference_utc

UTC = timezone.utc
NOW = datetime(2026, 11, 25, 15, 0, tzinfo=UTC)


class API:
    ACCOUNT_TRADE_MODE_DEMO = 0
    DEAL_TYPE_BUY = 0
    DEAL_TYPE_SELL = 1
    def __init__(self, rows=(), positions=(), orders=()):
        self.rows, self.positions, self.orders = rows, positions, orders
        self.calls = []
    def account_info(self):
        return NS(login=12345, server='ICMarketsSC-Demo', trade_mode=0, currency='USD')
    def terminal_info(self):
        return NS(connected=True)
    def positions_get(self):
        return list(self.positions)
    def orders_get(self):
        return list(self.orders)
    def history_deals_get(self, left, right):
        self.calls.append((left,right))
        return list(self.rows)

CONFIG = NS(EXPECTED_SERVER='ICMarketsSC-Demo', EXPECTED_ACCOUNT_LOGIN=12345)


def deal(utc, offset=2, ticket=21, type=0):
    msc = int((utc + timedelta(hours=offset)).timestamp() * 1000)
    return NS(ticket=ticket, time=msc//1000, time_msc=msc, type=type,
              symbol='GBPUSD', volume=.01, profit=0.48, commission=0., swap=0., fee=0.)


class TestReadOnly(unittest.TestCase):
    def test_reference_valid(self):
        ref = dict(source='NTP:test', estimated_epoch_at_receipt=1000, mono_at_receipt=10, round_trip_seconds=.2)
        stamp, quality = reference_utc(ref, mono_now=10.2, wall_now=1000.3)
        self.assertEqual(stamp.timestamp(), 1000.2)
        self.assertAlmostEqual(quality['windows_minus_ntp_seconds'], .1)

    def test_reference_wall_divergence(self):
        ref = dict(source='NTP:test', estimated_epoch_at_receipt=1000, mono_at_receipt=10, round_trip_seconds=.2)
        with self.assertRaisesRegex(ValueError, 'divergente'):
            reference_utc(ref, mono_now=10.2, wall_now=1002)

    def test_reference_expired(self):
        ref = dict(source='NTP:test', estimated_epoch_at_receipt=1000, mono_at_receipt=10, round_trip_seconds=.2)
        with self.assertRaisesRegex(ValueError, 'caducada'):
            reference_utc(ref, mono_now=14, wall_now=1004)

    def test_non_ntp_reference_rejected(self):
        with self.assertRaises(ValueError):
            reference_utc(dict(source='Windows'), mono_now=10, wall_now=1000)

    def test_missing_identity_rejected_before_history(self):
        api=API(); cfg=NS(EXPECTED_SERVER='ICMarketsSC-Demo', EXPECTED_ACCOUNT_LOGIN=42)
        with self.assertRaisesRegex(ValueError, 'identidad_demo'):
            collect(api,cfg,NOW,clock_report={})
        self.assertFalse(api.calls)

    def test_empty_day_reports_not_authorized(self):
        api=API(); report=collect(api,CONFIG,NOW,clock_report={})
        self.assertEqual(len(api.calls),3)
        self.assertEqual(report['deals_compra_venta_observados'],0)
        self.assertFalse(report['puede_generar_deal_clock'])
        self.assertFalse(report['safe_to_activate'])

    def test_old_deal_not_today(self):
        api=API(rows=[deal(datetime(2026,11,24,1,tzinfo=UTC))]); report=collect(api,CONFIG,NOW,clock_report={})
        self.assertEqual(report['deals_compra_venta_posibles_hoy'],0)
        self.assertEqual(report['deals_unicos_observados'],1)

    def test_today_trade_detected_but_not_authorized(self):
        api=API(rows=[deal(NOW-timedelta(hours=2))]); report=collect(api,CONFIG,NOW,clock_report={})
        self.assertEqual(report['deals_compra_venta_posibles_hoy'],1)
        self.assertFalse(report['offset_epoch_deals_actual_acreditado'])

    def test_day_boundary_ambiguity(self):
        midnight=NOW.replace(hour=0,minute=0,second=0,microsecond=0)
        api=API(rows=[deal(midnight,offset=2)]); report=collect(api,CONFIG,NOW,clock_report={})
        self.assertEqual(report['deals_compra_venta_con_dia_ambiguo'],1)
        self.assertEqual(report['deals_compra_venta_en_todas_las_hipotesis_hoy'],0)

    def test_duplicate_ticket_dedup(self):
        api=API(rows=[deal(NOW-timedelta(hours=2))]); report=collect(api,CONFIG,NOW,clock_report={})
        self.assertEqual(report['deals_unicos_observados'],1)

    def test_invalid_raw_time(self):
        with self.assertRaises(ValueError): raw_time(NS(time=3,time_msc=8000))

    def test_pending_positions_not_hidden(self):
        api=API(positions=['p'],orders=['o']); report=collect(api,CONFIG,NOW,clock_report={})
        self.assertEqual((report['posiciones_abiertas'],report['ordenes_pendientes']),(1,1))
        self.assertFalse(report['safe_to_activate'])

    def test_no_write_api_methods_used(self):
        api=API(); api.order_send=Mock(side_effect=AssertionError('order_sent'))
        api.order_check=Mock(side_effect=AssertionError('order_check'))
        collect(api,CONFIG,NOW,clock_report={})
        api.order_send.assert_not_called(); api.order_check.assert_not_called()

    def test_non_trade_events_not_counted_as_buy_sell(self):
        api=API(rows=[deal(NOW-timedelta(hours=1),type=10)]); report=collect(api,CONFIG,NOW,clock_report={})
        self.assertEqual(report['deals_unicos_observados'],1)
        self.assertEqual(report['deals_compra_venta_observados'],0)

    def test_query_none_fails_closed(self):
        api=API(); api.history_deals_get=lambda a,b:None
        with self.assertRaisesRegex(ValueError,'indisponible'):
            collect(api,CONFIG,NOW,clock_report={})

    def test_late_no_fake_current_evidence(self):
        api=API(rows=[deal(NOW-timedelta(minutes=1))]); report=collect(api,CONFIG,NOW,clock_report={})
        self.assertFalse(report['offset_consultas_actual_acreditado'])
        self.assertFalse(report['cobertura_pl_diario_acreditada'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
